#!/usr/bin/env python3
"""Met à jour ffbb.json : classements, résultats et calendriers des équipes du club.

Le script lit les pages publiques de competitions.ffbb.com (les mêmes qu'un
visiteur du site de la fédération) : aucune clé d'API ni compte n'est nécessaire.
Bibliothèque standard uniquement.

    python update_ffbb.py            # met à jour ffbb.json
    python update_ffbb.py --debug    # affiche en plus le détail des engagements

Le site FFBB est protégé contre les robots : le script s'identifie comme tel,
espace ses requêtes et s'arrête dès que le site refuse l'accès, sans chercher à
contourner la protection. Dans ce cas ffbb.json garde les dernières données
connues et le site du club continue de fonctionner (les liens vers la FFBB
restent affichés sur chaque équipe).
"""

from __future__ import annotations

import json
import re
import sys
import time
import urllib.error
import urllib.request
from datetime import datetime, timezone
from html.parser import HTMLParser
from pathlib import Path

BASE = "https://competitions.ffbb.com"
CLUB_PATH = "/ligues/occ/comites/0065/clubs/occ0065013"
SORTIE = Path("ffbb.json")
PAUSE_ENTRE_REQUETES = 4.0  # secondes : une quarantaine de pages par passage, sans presser le site

HEADERS = {
    "User-Agent": "Mozilla/5.0 (compatible; MajSiteClubBasket/1.0; resultats du club)",
    "Accept": "text/html,application/xhtml+xml",
    "Accept-Language": "fr-FR,fr;q=0.9",
}

# Équipe du site -> (catégorie FFBB, sexes FFBB acceptés, numéro d'équipe FFBB).
# À ajuster ici si le club engage une équipe de plus ou de moins.
EQUIPES_SITE = {
    "SG 1": ("SE", "M", 1),
    "SG 2": ("SE", "M", 2),
    "SF": ("SE", "F", 1),
    "U18 G1": ("U18", "M", 1),
    "U18 G2": ("U18", "M", 2),
    "U18 G3": ("U18", "M", 3),
    "U18 F": ("U18", "F", 1),
    "U15 G1": ("U15", "M", 1),
    "U15 G2": ("U15", "M", 2),
    "U15 F": ("U15", "F", 1),
    "U13 G": ("U13", "M", 1),
    "U13 F": ("U13", "F", 1),
    "U11 G": ("U11", "MX", 1),
    "U11 F": ("U11", "F", 1),
    "U9 G": ("U9", "MX", 1),
    "U9 F": ("U9", "F", 1),
}


class AccesRefuse(Exception):
    """Le site FFBB refuse l'accès (protection anti-robots) : on arrête tout."""


# ──────────────────────────── Récupération & décodage ────────────────────────────

def telecharger(chemin: str) -> str:
    req = urllib.request.Request(BASE + chemin, headers=HEADERS)
    try:
        with urllib.request.urlopen(req, timeout=30) as resp:
            return resp.read().decode("utf-8", errors="replace")
    except urllib.error.HTTPError as exc:
        if exc.code in (401, 403, 429, 503):
            raise AccesRefuse(f"HTTP {exc.code}") from exc
        raise
    finally:
        time.sleep(PAUSE_ENTRE_REQUETES)


def flux_de_donnees(html: str) -> str:
    """Reconstitue le flux de données que la page FFBB embarque dans ses <script>."""
    morceaux = []
    marqueur = "self.__next_f.push("
    for script in re.findall(r"<script[^>]*>(.*?)</script>", html, flags=re.S):
        script = script.strip()
        if not script.startswith(marqueur):
            continue
        corps = script[len(marqueur):]
        corps = corps[: corps.rfind(")")]
        try:
            bloc = json.loads(corps)
        except ValueError:
            continue
        if len(bloc) > 1 and isinstance(bloc[1], str):
            morceaux.append(bloc[1])
    return "".join(morceaux)


def objets_avec(flux: str, cle: str) -> list[dict]:
    """Renvoie les objets JSON du flux qui possèdent `cle` au premier niveau."""
    decodeur = json.JSONDecoder()
    trouves, vus = [], set()
    for m in re.finditer(r'"%s":' % re.escape(cle), flux):
        # On remonte jusqu'à l'accolade ouvrante de l'objet englobant.
        profondeur, j = 0, m.start() - 1
        while j >= 0:
            c = flux[j]
            if c in "}]":
                profondeur += 1
            elif c in "{[":
                if profondeur == 0:
                    break
                profondeur -= 1
            j -= 1
        if j < 0 or flux[j] != "{" or j in vus:
            continue
        vus.add(j)
        try:
            obj, _ = decodeur.raw_decode(flux[j:])
        except ValueError:
            continue
        if isinstance(obj, dict) and cle in obj:
            trouves.append(obj)
    return trouves


class _LecteurTableaux(HTMLParser):
    """Extrait les lignes des <tbody> : textes des cellules + liens de la ligne."""

    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.lignes: list[dict] = []
        self._tableau = -1
        self._dans_tbody = False
        self._ligne: dict | None = None
        self._dans_cellule = False

    def handle_starttag(self, tag, attrs):
        if tag == "table":
            self._tableau += 1
        elif tag == "tbody":
            self._dans_tbody = True
        elif tag == "tr" and self._dans_tbody:
            self._ligne = {"tableau": self._tableau, "textes": [], "liens": []}
        elif tag == "td" and self._ligne is not None:
            self._dans_cellule = True
        elif tag == "a" and self._ligne is not None:
            href = dict(attrs).get("href")
            if href:
                self._ligne["liens"].append(href)

    def handle_endtag(self, tag):
        if tag == "td":
            self._dans_cellule = False
        elif tag == "tr" and self._ligne is not None:
            self.lignes.append(self._ligne)
            self._ligne = None
        elif tag == "tbody":
            self._dans_tbody = False

    def handle_data(self, data):
        if self._ligne is not None and self._dans_cellule:
            texte = data.strip()
            if texte:
                self._ligne["textes"].append(texte)


def entier(valeur) -> int | None:
    try:
        return int(str(valeur).strip())
    except (TypeError, ValueError):
        return None


# ──────────────────────────────── Lecture des pages ────────────────────────────────

def lire_engagements() -> list[dict]:
    """Toutes les équipes engagées par le club (championnats, coupes, brassages)."""
    flux = flux_de_donnees(telecharger(CLUB_PATH))
    engagements, vus = [], set()
    for obj in objets_avec(flux, "previousRanking"):
        ident = str(obj.get("id") or "")
        if not ident or ident in vus or not obj.get("categorie"):
            continue
        vus.add(ident)
        engagements.append(obj)
    return engagements


def nom_equipe(engagement, nom_secours=None) -> str:
    if isinstance(engagement, dict) and engagement.get("nom"):
        nom = str(engagement["nom"]).strip()
        numero = str(engagement.get("numeroEquipe") or "").strip()
        return f"{nom} - {numero}" if numero else nom
    return str(nom_secours).strip()


def lire_calendrier(ident: str) -> tuple[list[dict], int | None]:
    """Matchs d'un engagement + numéro d'équipe FFBB du club dans cette compétition."""
    flux = flux_de_donnees(telecharger(f"{CLUB_PATH}/equipes/{ident}"))
    matchs, numero, vus = [], None, set()
    for r in objets_avec(flux, "date_rencontre"):
        rid = str(r.get("id") or "")
        date = r.get("date_rencontre")
        if not rid or rid in vus or not date:
            continue
        vus.add(rid)
        e1, e2 = r.get("idEngagementEquipe1"), r.get("idEngagementEquipe2")
        id1 = str(e1.get("id")) if isinstance(e1, dict) else None
        id2 = str(e2.get("id")) if isinstance(e2, dict) else None
        if ident not in (id1, id2):
            continue
        domicile = id1 == ident
        nous, eux = (e1, e2) if domicile else (e2, e1)
        if numero is None:
            numero = entier(nous.get("numeroEquipe"))
        nom_secours = r.get("nomEquipe2" if domicile else "nomEquipe1")
        if not isinstance(eux, dict) and not nom_secours:
            continue  # journée sans adversaire : le club est exempt
        score1, score2 = entier(r.get("resultatEquipe1")), entier(r.get("resultatEquipe2"))
        joue = bool(r.get("joue")) and score1 is not None and score2 is not None
        matchs.append({
            "date": str(date)[:16],
            "journee": str(r.get("numeroJournee") or ""),
            "domicile": domicile,
            "adversaire": nom_equipe(eux, nom_secours),
            "joue": joue,
            "score_club": (score1 if domicile else score2) if joue else None,
            "score_adv": (score2 if domicile else score1) if joue else None,
            "forfait_general": bool(isinstance(eux, dict) and eux.get("forfaitGeneral")),
        })
    matchs.sort(key=lambda m: m["date"])
    return matchs, numero


def lire_classement(ident: str) -> list[dict]:
    """Classement complet de la poule d'un engagement."""
    lecteur = _LecteurTableaux()
    lecteur.feed(telecharger(f"{CLUB_PATH}/equipes/{ident}/classement"))
    suffixe = f"/equipes/{ident}"
    tableaux = {l["tableau"] for l in lecteur.lignes if any(h.endswith(suffixe) for h in l["liens"])}
    if not tableaux:
        return []
    tableau = min(tableaux)
    classement = []
    for ligne in lecteur.lignes:
        t = ligne["textes"]
        if ligne["tableau"] != tableau or len(t) < 10 or entier(t[0]) is None:
            continue
        if t[1].strip().upper() == "EXEMPT":
            continue  # place vide de la poule, pas une équipe
        classement.append({
            "pos": len(classement) + 1,
            "equipe": t[1],
            "pts": entier(t[2]),
            "j": entier(t[3]),
            "g": entier(t[4]),
            "p": entier(t[5]),
            "n": entier(t[6]),
            "pour": entier(t[-3]),
            "contre": entier(t[-2]),
            "diff": entier(t[-1]),
            "club": any(h.endswith(suffixe) for h in ligne["liens"]),
        })
    return classement


# ──────────────────────────────── Assemblage ────────────────────────────────

def equipe_du_site(categorie: str, sexe: str, numero: int | None) -> str | None:
    for nom, (cat, sexes, num) in EQUIPES_SITE.items():
        if cat == categorie and sexe in sexes and num == (numero or 1):
            return nom
    return None


def construire(anciennes: dict, debug: bool = False) -> tuple[dict, set[str], bool]:
    """Renvoie (équipes lues en entier, équipes à conserver telles quelles, lecture sans accroc)."""
    engagements = lire_engagements()
    if not engagements:
        raise RuntimeError("aucun engagement trouvé sur la page du club")
    print(f"{len(engagements)} engagements trouvés sur la page du club.")

    par_equipe: dict[str, list[dict]] = {}
    incomplets: set[tuple[str, str]] = set()  # (catégorie, sexe) dont une page a manqué
    a_conserver: set[str] = set()             # équipes qui gardent leurs données précédentes
    interrompu = False
    propre = True

    for eng in engagements:
        ident = str(eng["id"])
        code = str(eng.get("competition") or "")
        famille = (str(eng.get("categorie")), str(eng.get("sexe")))
        if interrompu:
            incomplets.add(famille)
            continue
        try:
            matchs, numero = lire_calendrier(ident)
        except AccesRefuse as exc:
            print(f"  ! accès refusé par le site FFBB ({exc}) : arrêt de la lecture.")
            interrompu = True
            incomplets.add(famille)
            continue
        except Exception as exc:  # une page en erreur ne doit pas tout bloquer
            print(f"  ! calendrier {code} ({ident}) : {exc}")
            incomplets.add(famille)
            propre = False
            continue
        numero = numero or entier(eng.get("numeroEquipe"))
        nom = equipe_du_site(famille[0], famille[1], numero)
        if debug:
            print(f"  {code:<28} cat={famille[0]:<4} sexe={famille[1]} n°={numero} "
                  f"type={eng.get('type')} pos={eng.get('position')} matchs={len(matchs)} -> {nom}")
        if nom:
            par_equipe.setdefault(nom, []).append({"eng": eng, "matchs": matchs})

    equipes = {}
    sans_engagement = []
    for nom, (cat, sexes, _numero) in EQUIPES_SITE.items():
        blocs = par_equipe.get(nom)
        # Équipe lue partiellement : on garde ses données précédentes plutôt qu'un calendrier tronqué.
        if any(c == cat and s in sexes for c, s in incomplets):
            a_conserver.add(nom)
            continue
        if not blocs:
            sans_engagement.append(nom)
            continue
        # Calendrier soudain vide alors qu'il ne l'était pas : la page FFBB a dû changer de forme.
        if not any(b["matchs"] for b in blocs) and (anciennes.get(nom) or {}).get("matchs"):
            print(f"  ! {nom} : calendrier vide inattendu, données précédentes conservées")
            a_conserver.add(nom)
            continue
        # Championnat en cours = engagement classé dont le dernier match est le plus tardif.
        classes = [b for b in blocs if entier(b["eng"].get("position")) and b["eng"].get("type") == "DIV"]
        classes = classes or [b for b in blocs if entier(b["eng"].get("position"))]
        principal = max(classes or blocs, key=lambda b: b["matchs"][-1]["date"] if b["matchs"] else "")
        eng = principal["eng"]
        ident = str(eng["id"])
        liens = {
            "calendrier": f"{BASE}{CLUB_PATH}/equipes/{ident}",
            "classement": f"{BASE}{CLUB_PATH}/equipes/{ident}/classement",
        }

        classement = []
        if classes and not interrompu:
            try:
                classement = lire_classement(ident)
            except AccesRefuse as exc:
                print(f"  ! accès refusé par le site FFBB ({exc}) : arrêt de la lecture.")
                interrompu = True
            except Exception as exc:
                print(f"  ! classement {nom} : {exc}")
                propre = False
        if not classement:
            ancienne = anciennes.get(nom) or {}
            if (ancienne.get("liens") or {}).get("classement") == liens["classement"]:
                classement = ancienne.get("classement") or []

        matchs = []
        for bloc in blocs:
            libelle = str(bloc["eng"].get("label") or bloc["eng"].get("competition") or "").strip()
            for m in bloc["matchs"]:
                matchs.append({**m, "competition": libelle})
        matchs.sort(key=lambda m: m["date"])

        ligne_club = next((l for l in classement if l["club"]), None)
        equipes[nom] = {
            "competition": str(eng.get("label") or "").strip(),
            "code": str(eng.get("competition") or "").strip(),
            "poule": str(eng.get("poule") or "").strip(),
            "position": (ligne_club or {}).get("pos") or entier(eng.get("position")),
            "nb_equipes": len(classement) or None,
            "liens": liens,
            "classement": classement,
            "matchs": matchs,
        }
        print(f"  OK {nom:<7} {equipes[nom]['code']:<10} {len(classement):>2} équipes classées, "
              f"{len(matchs):>2} matchs")
    complet = propre and not interrompu and not a_conserver
    # Une équipe sans engagement n'est retirée que si tout le reste a été lu sans accroc :
    # sinon c'est peut-être seulement son numéro d'équipe qui n'a pas pu être lu.
    if not complet:
        a_conserver.update(sans_engagement)
    return equipes, a_conserver, complet


def main() -> int:
    debug = "--debug" in sys.argv
    ancien = {}
    if SORTIE.exists():
        try:
            ancien = json.loads(SORTIE.read_text(encoding="utf-8"))
        except ValueError:
            ancien = {}
    anciennes = ancien.get("equipes") if isinstance(ancien.get("equipes"), dict) else {}

    try:
        equipes, a_conserver, complet = construire(anciennes, debug)
    except AccesRefuse as exc:
        print(f"::warning::Le site FFBB a refusé l'accès ({exc}) : {SORTIE} est conservé tel quel.")
        return 1
    except Exception as exc:
        print(f"::warning::Lecture FFBB impossible ({exc}) : {SORTIE} est conservé tel quel.")
        return 1

    if not complet:
        print("::warning::Lecture FFBB incomplète : mise à jour partielle, date de vérification inchangée.")

    # Une équipe qui n'a pas pu être relue en entier garde ses dernières données connues.
    for nom in sorted(a_conserver):
        if nom in anciennes:
            equipes[nom] = anciennes[nom]
            print(f"  ~ {nom} : données précédentes conservées")

    if not equipes:
        print(f"::warning::Aucune équipe reconnue : {SORTIE} est conservé tel quel.")
        return 1

    equipes = {nom: equipes[nom] for nom in EQUIPES_SITE if nom in equipes}
    # Lecture incomplète : on enregistre ce qui a pu être lu, mais le script se termine en
    # erreur pour que l'échec soit visible dans l'onglet Actions de GitHub.
    if not complet and equipes == anciennes:
        print("Rien de nouveau n'a pu être lu.")
        return 1

    # "updated_at" = dernière lecture complète réussie. Le site s'en sert pour ne pas
    # présenter comme à jour des résultats que le script n'arrive plus à relire.
    maintenant = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    sortie = {
        "updated_at": maintenant if complet else (ancien.get("updated_at") or maintenant),
        "source": BASE + CLUB_PATH,
        "equipes": equipes,
    }
    SORTIE.write_text(json.dumps(sortie, ensure_ascii=False, indent=1) + "\n", encoding="utf-8", newline="\n")
    print(f"{SORTIE} enregistré : {len(equipes)} équipes"
          + ("." if equipes != anciennes else " (aucun changement, date de vérification actualisée)."))
    return 0 if complet else 1


if __name__ == "__main__":
    sys.exit(main())
