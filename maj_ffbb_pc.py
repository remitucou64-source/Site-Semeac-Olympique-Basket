#!/usr/bin/env python3
"""Mise à jour automatique des résultats FFBB du site, depuis un PC Windows.

INSTALLATION : « python maj_ffbb_pc.py --installer » (ou double-clic sur ce fichier). Si le PC est
déjà connecté à GitHub dans git, il n'y a rien à saisir ; sinon une petite fenêtre demande un jeton
GitHub, voir plus bas. C'est tout : ensuite, le PC relit les pages de la FFBB
le samedi à 23 h 30, le dimanche à 23 h, le lundi à 8 h et le mercredi à 13 h, et envoie
ffbb.json sur GitHub ; le site se met à jour tout seul. Si le PC est éteint ou en veille à
l'heure prévue, la mise à jour se fait dès qu'il est rallumé.

Pourquoi un PC : depuis le 9 décembre 2026, le site de la FFBB refuse les serveurs de GitHub
(HTTP 403 dès la première page). Depuis une connexion ordinaire, la même lecture passe :
une page toutes les 4 secondes, avec un User-Agent qui dit qu'il s'agit d'un robot.

Accès à GitHub : la connexion GitHub déjà enregistrée dans git sur ce PC (Git Credential Manager,
celle qu'utilise « git push »), redemandée à git à chaque passage et jamais recopiée. À défaut,
un jeton GitHub (« fine-grained token ») : le bouton « Ouvrir GitHub » de la fenêtre ouvre la page
de création avec le nom, l'expiration (aucune) et « Contents : Read and write » déjà remplis ; il
reste à choisir « Only select repositories » → Site-Semeac-Olympique-Basket, puis « Generate token ».
Il est enregistré chiffré pour la session Windows (il ne sert qu'à envoyer ffbb.json) et ne
s'affiche nulle part.

git n'est pas indispensable (voir le jeton). Bibliothèque standard de Python uniquement.
  python maj_ffbb_pc.py                 installation, ou menu si c'est déjà installé (double-clic)
  python maj_ffbb_pc.py --installer     installation, sans menu ni pause (depuis un terminal)
  python maj_ffbb_pc.py --tache         une mise à jour (ce que lance la tâche planifiée)
  python maj_ffbb_pc.py --desinstaller  supprime la tâche planifiée et le jeton
Journal : %LOCALAPPDATA%\\MajFFBB-SOB\\journal.txt
"""

from __future__ import annotations

import base64
import json
import os
import shutil
import subprocess
import sys
import tempfile
import time
import urllib.error
import urllib.parse
import urllib.request
import webbrowser
from datetime import datetime, timedelta
from pathlib import Path

DEPOT_GITHUB = "remitucou64-source/Site-Semeac-Olympique-Basket"
BRANCHE = "main"
API = os.environ.get("MAJFFBB_API", "https://api.github.com").rstrip("/")
NOM_TACHE = "MAJ FFBB - Semeac Olympique Basket"
DOSSIER = Path(os.environ.get("MAJFFBB_DOSSIER")
               or Path(os.environ.get("LOCALAPPDATA") or Path.home()) / "MajFFBB-SOB")
TRAVAIL = DOSSIER / "travail"
JOURNAL = DOSSIER / "journal.txt"
JETON = DOSSIER / "jeton.bin"
DERNIERE_LECTURE = DOSSIER / "derniere-lecture.txt"
VERROU = DOSSIER / "en-cours.verrou"
ECART_MINIMUM = timedelta(hours=3)   # pas deux lectures complètes de la FFBB à moins de 3 heures
# Page de création du jeton, pré-remplie (paramètres documentés par GitHub depuis août 2025)
LIEN_JETON = "https://github.com/settings/personal-access-tokens/new?" + urllib.parse.urlencode({
    "name": "MAJ FFBB site SOB", "target_name": DEPOT_GITHUB.split("/")[0], "expires_in": "none",
    "contents": "write", "description": "Envoi automatique de ffbb.json (résultats FFBB du site du club)"})

# Sous Windows, aucune fenêtre ne doit s'ouvrir pour Python pendant la tâche planifiée
SANS_FENETRE = getattr(subprocess, "CREATE_NO_WINDOW", 0)


def journal(texte: str) -> None:
    ligne = f"{datetime.now():%Y-%m-%d %H:%M:%S}  {texte}"
    if sys.stdout:
        try:
            print(ligne, flush=True)
        except (OSError, ValueError):
            pass
    DOSSIER.mkdir(parents=True, exist_ok=True)
    with JOURNAL.open("a", encoding="utf-8") as f:
        f.write(ligne + "\n")


# ──────────────────────────── Jeton GitHub, chiffré pour la session Windows ────────────────────────────

def _dpapi(donnees: bytes, chiffrer: bool) -> bytes:
    import ctypes
    from ctypes import wintypes

    class Blob(ctypes.Structure):
        _fields_ = [("cbData", wintypes.DWORD), ("pbData", ctypes.POINTER(ctypes.c_char))]

    tampon = ctypes.create_string_buffer(donnees, len(donnees))
    entree = Blob(len(donnees), ctypes.cast(tampon, ctypes.POINTER(ctypes.c_char)))
    sortie = Blob()
    crypt32, kernel32 = ctypes.windll.crypt32, ctypes.windll.kernel32
    kernel32.LocalFree.argtypes = [ctypes.c_void_p]
    fonction = crypt32.CryptProtectData if chiffrer else crypt32.CryptUnprotectData
    fonction.argtypes = [ctypes.POINTER(Blob), ctypes.c_void_p, ctypes.c_void_p, ctypes.c_void_p,
                         ctypes.c_void_p, wintypes.DWORD, ctypes.POINTER(Blob)]
    if not fonction(ctypes.byref(entree), None, None, None, None, 0x1, ctypes.byref(sortie)):
        raise OSError("chiffrement Windows (DPAPI) impossible")
    try:
        return ctypes.string_at(sortie.pbData, sortie.cbData)
    finally:
        kernel32.LocalFree(ctypes.cast(sortie.pbData, ctypes.c_void_p))


def enregistrer_jeton(jeton: str) -> None:
    DOSSIER.mkdir(parents=True, exist_ok=True)
    brut = jeton.encode("utf-8")
    if os.name == "nt":
        JETON.write_bytes(_dpapi(brut, chiffrer=True))
    else:
        JETON.write_bytes(brut)
        JETON.chmod(0o600)


def lire_jeton() -> str:
    if not JETON.exists():
        return ""
    brut = JETON.read_bytes()
    try:
        return (_dpapi(brut, chiffrer=False) if os.name == "nt" else brut).decode("utf-8").strip()
    except OSError:
        return ""


def jeton_git() -> str:
    """La connexion GitHub déjà enregistrée dans git sur ce PC (celle de « git push »), s'il y en a une.
    Ne demande jamais rien : sans connexion enregistrée, renvoie ""."""
    env = dict(os.environ, GIT_TERMINAL_PROMPT="0", GCM_INTERACTIVE="never")
    DOSSIER.mkdir(parents=True, exist_ok=True)   # lancé hors de tout dépôt git
    try:
        res = subprocess.run(["git", "credential", "fill"], input="protocol=https\nhost=github.com\n\n",
                             capture_output=True, text=True, encoding="utf-8", errors="replace", env=env,
                             cwd=DOSSIER, timeout=60, creationflags=SANS_FENETRE)
    except (OSError, subprocess.SubprocessError):
        return ""
    if res.returncode != 0:
        return ""
    for ligne in res.stdout.splitlines():
        if ligne.startswith("password="):
            return ligne[len("password="):].strip()
    return ""


def jetons_possibles():
    """D'abord le jeton enregistré par l'installation, sinon la connexion GitHub de git."""
    deja = lire_jeton()
    if deja:
        yield deja
    git = jeton_git()
    if git and git != deja:
        yield git


# ──────────────────────────── GitHub (API) ────────────────────────────

class ErreurGitHub(Exception):
    def __init__(self, code: int, message: str):
        super().__init__(f"HTTP {code} : {message}")
        self.code = code


def github(methode: str, chemin: str, jeton: str, corps: dict | None = None) -> dict:
    req = urllib.request.Request(
        f"{API}/repos/{DEPOT_GITHUB}/{chemin}", method=methode,
        data=json.dumps(corps).encode("utf-8") if corps is not None else None,
        headers={"Authorization": f"Bearer {jeton}", "Accept": "application/vnd.github+json",
                 "X-GitHub-Api-Version": "2022-11-28", "User-Agent": "MajFFBB-SOB",
                 "Content-Type": "application/json"})
    try:
        with urllib.request.urlopen(req, timeout=60) as resp:
            return json.loads(resp.read().decode("utf-8") or "{}")
    except urllib.error.HTTPError as exc:
        try:
            message = json.loads(exc.read().decode("utf-8")).get("message", "")
        except ValueError:
            message = ""
        raise ErreurGitHub(exc.code, message or exc.reason) from exc


def lire_fichier(nom: str, jeton: str) -> tuple[bytes, str]:
    """Contenu et identifiant (sha) d'un fichier du dépôt, sur la branche main."""
    info = github("GET", f"contents/{nom}?ref={BRANCHE}", jeton)
    return base64.b64decode(info.get("content", "")), info.get("sha", "")


def envoyer_ffbb(contenu: bytes, sha: str, jeton: str) -> None:
    for _ in range(3):
        try:
            github("PUT", "contents/ffbb.json", jeton, {
                "message": "MAJ auto données FFBB", "branch": BRANCHE, "sha": sha,
                "content": base64.b64encode(contenu).decode("ascii")})
            return
        except ErreurGitHub as exc:
            if exc.code not in (409, 422):
                raise
            # ffbb.json a changé sur GitHub entre-temps : on reprend son identifiant et on réessaie
            sha = lire_fichier("ffbb.json", jeton)[1]
    raise ErreurGitHub(409, "ffbb.json modifié en même temps sur GitHub")


def expliquer(exc: ErreurGitHub) -> str:
    if exc.code == 401:
        return "le jeton GitHub est refusé (mal copié, expiré ou supprimé)."
    if exc.code in (403, 404):
        return ("le jeton GitHub n'a pas accès au dépôt : il faut « Only select repositories » → "
                "Site-Semeac-Olympique-Basket, et Contents en « Read and write ».")
    return str(exc)


# ──────────────────────────── Une mise à jour ────────────────────────────

def python_console() -> str:
    """python.exe plutôt que pythonw.exe pour lancer update_ffbb.py (on lit ce qu'il affiche)."""
    exe = Path(sys.executable)
    if exe.name.lower() == "pythonw.exe" and (exe.parent / "python.exe").exists():
        return str(exe.parent / "python.exe")
    return str(exe)


def mettre_a_jour(forcer: bool) -> int:
    if not forcer and DERNIERE_LECTURE.exists():
        try:
            derniere = datetime.fromisoformat(DERNIERE_LECTURE.read_text(encoding="utf-8").strip())
            if datetime.now() - derniere < ECART_MINIMUM:
                journal(f"Dernière lecture réussie à {derniere:%H:%M} : rien à faire.")
                return 0
        except ValueError:
            pass

    # Les dernières versions du lecteur FFBB et des données, directement depuis GitHub
    refus = None
    for jeton in jetons_possibles():
        try:
            lecteur, _ = lire_fichier("update_ffbb.py", jeton)
            avant, sha = lire_fichier("ffbb.json", jeton)
            break
        except ErreurGitHub as exc:
            refus = exc
        except OSError as exc:
            journal(f"GitHub injoignable ({exc}) : mise à jour reportée.")
            return 1
    else:
        if refus:
            journal(f"GitHub : {expliquer(refus)} Relancer « python maj_ffbb_pc.py --installer ».")
        else:
            journal("Pas d'accès à GitHub (ni connexion GitHub dans git, ni jeton) : "
                    "relancer « python maj_ffbb_pc.py --installer ».")
        return 1
    shutil.rmtree(TRAVAIL, ignore_errors=True)
    TRAVAIL.mkdir(parents=True)
    (TRAVAIL / "update_ffbb.py").write_bytes(lecteur)
    (TRAVAIL / "ffbb.json").write_bytes(avant)

    journal("Lecture des pages FFBB (environ 3 minutes)…")
    env = dict(os.environ, PYTHONIOENCODING="utf-8")
    try:
        res = subprocess.run([python_console(), "-u", "update_ffbb.py"], cwd=TRAVAIL, env=env,
                             stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                             timeout=1200, creationflags=SANS_FENETRE)
        code = res.returncode
        for l in res.stdout.decode("utf-8", errors="replace").splitlines():
            if l.strip():
                journal(f"   {l.rstrip()}")
    except subprocess.TimeoutExpired:
        journal("   lecture FFBB arrêtée au bout de 20 minutes")
        code = 1
    if code == 0:
        DERNIERE_LECTURE.write_text(datetime.now().isoformat(timespec="seconds"), encoding="utf-8")

    # Comme avant sur GitHub : ce qui a pu être lu est envoyé, ffbb.json n'est jamais vidé
    apres = (TRAVAIL / "ffbb.json").read_bytes().replace(b"\r\n", b"\n")
    if apres == avant.replace(b"\r\n", b"\n"):
        journal("Aucun changement dans ffbb.json.")
        return code
    try:
        envoyer_ffbb(apres, sha, jeton)
    except ErreurGitHub as exc:
        journal(f"Envoi sur GitHub impossible : {expliquer(exc)}")
        return 1
    except OSError as exc:
        journal(f"Envoi sur GitHub impossible ({exc}).")
        return 1
    journal("ffbb.json envoyé sur GitHub : le site sera à jour dans quelques minutes.")
    return code


def mettre_a_jour_une_seule_fois(forcer: bool) -> int:
    """Une seule mise à jour à la fois, même si la tâche et un lancement à la main se croisent."""
    DOSSIER.mkdir(parents=True, exist_ok=True)
    try:
        fd = os.open(VERROU, os.O_CREAT | os.O_EXCL | os.O_WRONLY)
    except FileExistsError:
        try:
            age = time.time() - VERROU.stat().st_mtime
        except OSError:
            age = 0
        if age < 30 * 60:
            journal("Une mise à jour est déjà en cours : rien à faire.")
            return 0
        VERROU.unlink(missing_ok=True)   # verrou laissé par une mise à jour interrompue
        fd = os.open(VERROU, os.O_CREAT | os.O_EXCL | os.O_WRONLY)
    os.close(fd)
    try:
        return mettre_a_jour(forcer)
    except Exception as exc:   # la tâche planifiée n'a pas de fenêtre : l'erreur doit finir dans le journal
        journal(f"Erreur inattendue : {exc!r}")
        return 1
    finally:
        VERROU.unlink(missing_ok=True)


# ──────────────────────────── Tâche planifiée Windows ────────────────────────────

PASSAGES = [("Saturday", "23:30"), ("Sunday", "23:00"), ("Monday", "08:00"), ("Wednesday", "13:00")]


def xml_tache(commande: str, script: Path) -> str:
    def esc(t: str) -> str:
        return t.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;").replace('"', "&quot;")

    depart = datetime.now().date().isoformat()
    declencheurs = "".join(f"""
    <CalendarTrigger>
      <StartBoundary>{depart}T{heure}:00</StartBoundary>
      <Enabled>true</Enabled>
      <ScheduleByWeek>
        <DaysOfWeek>
          <{jour} />
        </DaysOfWeek>
        <WeeksInterval>1</WeeksInterval>
      </ScheduleByWeek>
    </CalendarTrigger>""" for jour, heure in PASSAGES)
    utilisateur = f"{os.environ.get('USERDOMAIN', '')}\\{os.environ.get('USERNAME', '')}".lstrip("\\")
    return f"""<?xml version="1.0" encoding="UTF-16"?>
<Task version="1.2" xmlns="http://schemas.microsoft.com/windows/2004/02/mit/task">
  <RegistrationInfo>
    <Description>Relit les résultats et classements du Séméac Olympique Basket sur le site de la FFBB et met à jour le site du club.</Description>
  </RegistrationInfo>
  <Triggers>{declencheurs}
  </Triggers>
  <Principals>
    <Principal id="Author">
      <UserId>{esc(utilisateur)}</UserId>
      <LogonType>InteractiveToken</LogonType>
      <RunLevel>LeastPrivilege</RunLevel>
    </Principal>
  </Principals>
  <Settings>
    <MultipleInstancesPolicy>IgnoreNew</MultipleInstancesPolicy>
    <DisallowStartIfOnBatteries>false</DisallowStartIfOnBatteries>
    <StopIfGoingOnBatteries>false</StopIfGoingOnBatteries>
    <AllowHardTerminate>true</AllowHardTerminate>
    <StartWhenAvailable>true</StartWhenAvailable>
    <RunOnlyIfNetworkAvailable>true</RunOnlyIfNetworkAvailable>
    <IdleSettings>
      <StopOnIdleEnd>false</StopOnIdleEnd>
      <RestartOnIdle>false</RestartOnIdle>
    </IdleSettings>
    <AllowStartOnDemand>true</AllowStartOnDemand>
    <Enabled>true</Enabled>
    <Hidden>false</Hidden>
    <RunOnlyIfIdle>false</RunOnlyIfIdle>
    <WakeToRun>false</WakeToRun>
    <ExecutionTimeLimit>PT30M</ExecutionTimeLimit>
    <Priority>7</Priority>
  </Settings>
  <Actions Context="Author">
    <Exec>
      <Command>{esc(commande)}</Command>
      <Arguments>{esc(f'"{script}" --tache')}</Arguments>
      <WorkingDirectory>{esc(str(DOSSIER))}</WorkingDirectory>
    </Exec>
  </Actions>
</Task>
"""


def creer_tache() -> tuple[bool, str]:
    """Copie ce script à côté du journal et crée la tâche planifiée (sans fenêtre : pythonw.exe)."""
    script = DOSSIER / "maj_ffbb_pc.py"
    if Path(__file__).resolve() != script.resolve():
        shutil.copyfile(__file__, script)
    exe = Path(sys.executable)
    commande = exe.parent / "pythonw.exe" if (exe.parent / "pythonw.exe").exists() else exe
    with tempfile.TemporaryDirectory() as tmp:
        fichier = Path(tmp) / "tache.xml"
        fichier.write_text(xml_tache(str(commande), script), encoding="utf-16")
        res = subprocess.run(["schtasks", "/Create", "/TN", NOM_TACHE, "/XML", str(fichier), "/F"],
                             capture_output=True, text=True)
    if res.returncode == 0:
        return True, ""
    # Plan B, plus simple : mêmes jours, une seule heure (sans rattrapage si le PC était éteint)
    res2 = subprocess.run(["schtasks", "/Create", "/TN", NOM_TACHE, "/SC", "WEEKLY", "/D", "SAT,SUN,MON,WED",
                           "/ST", "23:00", "/TR", f'"{commande}" "{script}" --tache', "/F"],
                          capture_output=True, text=True)
    if res2.returncode == 0:
        return True, "tâche simplifiée (23 h les samedi, dimanche, lundi et mercredi)"
    return False, (res.stderr or res.stdout or res2.stderr or res2.stdout).strip()


def supprimer_tache() -> None:
    subprocess.run(["schtasks", "/Delete", "/TN", NOM_TACHE, "/F"], capture_output=True, text=True)


def tache_installee() -> bool:
    if os.name != "nt":
        return False
    return subprocess.run(["schtasks", "/Query", "/TN", NOM_TACHE], capture_output=True).returncode == 0


# ──────────────────────────── Installation guidée ────────────────────────────

def verifier_jeton(jeton: str) -> str:
    """Message d'erreur, ou "" si le jeton peut lire et modifier ffbb.json."""
    if not jeton:
        return "Collez le jeton (il commence par github_pat_)."
    try:
        contenu, _ = lire_fichier("ffbb.json", jeton)
        # Essai d'écriture sans effet : l'identifiant (sha) est volontairement faux. GitHub répond
        # 409 ou 422 si le jeton a le droit d'écrire, 403 ou 404 sinon. Rien n'est modifié.
        github("PUT", "contents/ffbb.json", jeton, {
            "message": "vérification du jeton", "branch": BRANCHE, "sha": "0" * 40,
            "content": base64.b64encode(contenu).decode("ascii")})
    except ErreurGitHub as exc:
        return "" if exc.code in (409, 422) else "Refusé : " + expliquer(exc)
    except OSError as exc:
        return f"GitHub injoignable ({exc}). Vérifiez la connexion internet."
    return ""


def fenetre_jeton() -> str | None:
    """Petite fenêtre où coller le jeton. "" si annulé, None si aucune fenêtre ne peut s'ouvrir."""
    try:
        import tkinter as tk
        racine = tk.Tk()
    except Exception:
        return None
    resultat = {"jeton": ""}

    def ouvrir() -> None:
        racine.attributes("-topmost", False)   # laisser passer le navigateur devant
        webbrowser.open(LIEN_JETON)

    def valider(_evenement=None) -> None:
        jeton = saisie.get().strip()
        etat.config(text="Vérification…", fg="#555555")
        racine.update_idletasks()
        erreur = verifier_jeton(jeton)
        if erreur:
            etat.config(text=erreur, fg="#b00020")
            return
        resultat["jeton"] = jeton
        racine.destroy()

    racine.title("Site du SOB : mise à jour des résultats FFBB")
    racine.resizable(False, False)
    racine.attributes("-topmost", True)
    cadre = tk.Frame(racine, padx=18, pady=14)
    cadre.pack()
    tk.Label(cadre, justify="left", wraplength=480, text=(
        "Pour envoyer les résultats sur le site, ce PC a besoin d'un jeton GitHub "
        "(un accès limité au dépôt du site).\n\n"
        "1. Cliquez sur « Ouvrir GitHub » (connectez-vous si besoin).\n"
        "2. Le nom, l'expiration et « Contents : Read and write » sont déjà remplis.\n"
        "3. Dans « Repository access », choisissez « Only select repositories », "
        "puis Site-Semeac-Olympique-Basket.\n"
        "4. Cliquez sur « Generate token », copiez le jeton (github_pat_…) et collez-le ici :"
    )).pack(anchor="w")
    tk.Button(cadre, text="Ouvrir GitHub", command=ouvrir).pack(anchor="w", pady=8)
    saisie = tk.Entry(cadre, show="•", width=62)
    saisie.pack(fill="x")
    saisie.bind("<Return>", valider)
    etat = tk.Label(cadre, text="", justify="left", wraplength=480)
    etat.pack(anchor="w", pady=(6, 0))
    boutons = tk.Frame(cadre)
    boutons.pack(anchor="e", pady=(10, 0))
    tk.Button(boutons, text="Annuler", command=racine.destroy).pack(side="right", padx=(8, 0))
    tk.Button(boutons, text="Valider", command=valider).pack(side="right")
    racine.lift()
    racine.focus_force()
    saisie.focus_set()
    racine.mainloop()
    return resultat["jeton"]


def demander_jeton() -> str:
    jeton = fenetre_jeton()
    if jeton is not None:
        return jeton
    # Python sans tkinter : dans la console, si c'est possible
    if not (sys.stdin and sys.stdin.isatty()):
        print("Impossible d'ouvrir la fenêtre du jeton : lancer ce fichier par un double-clic.")
        return ""
    import getpass
    print(f"""
Il faut un jeton GitHub (un accès limité au dépôt du site) :
  1. Ouvrir {LIEN_JETON}
  2. Repository access : « Only select repositories » → Site-Semeac-Olympique-Basket
  3. Vérifier que Contents est en « Read and write », puis « Generate token »
""")
    for _ in range(3):
        jeton = getpass.getpass("Collez le jeton puis Entrée (rien ne s'affiche, c'est normal) : ").strip()
        erreur = verifier_jeton(jeton)
        if not erreur:
            return jeton
        print(f"  → {erreur}")
    return ""


def installer() -> int:
    print("Installation de la mise à jour automatique des résultats FFBB du site.")
    if os.name != "nt":
        print("RÉSULTAT : ce script s'installe sous Windows (sur Mac ou Linux, lancer « --tache » avec cron).")
        return 1
    deja, git = lire_jeton(), ""
    if deja and not verifier_jeton(deja):
        print("Jeton GitHub déjà enregistré sur ce PC, et toujours valide : on le garde.")
    elif (git := jeton_git()) and not verifier_jeton(git):
        JETON.unlink(missing_ok=True)
        print("Connexion GitHub de git trouvée sur ce PC, avec le droit d'écrire dans le dépôt : "
              "elle sera utilisée, rien à saisir.")
    else:
        if git:
            print("La connexion GitHub de git sur ce PC n'a pas le droit d'écrire dans le dépôt du site.")
        print("Une fenêtre s'ouvre pour coller un jeton GitHub…")
        jeton = demander_jeton()
        if not jeton:
            print("RÉSULTAT : pas d'accès GitHub valide, rien n'a été installé.")
            return 1
        enregistrer_jeton(jeton)
        print("Jeton GitHub vérifié et enregistré (chiffré).")
    ok, detail = creer_tache()
    if not ok:
        print(f"RÉSULTAT : la tâche planifiée n'a pas pu être créée : {detail}")
        return 1
    print(f"Tâche planifiée « {NOM_TACHE} » installée : "
          f"{detail or 'samedi 23 h 30, dimanche 23 h, lundi 8 h, mercredi 13 h'}.")
    print("Première mise à jour maintenant, pour vérifier que tout marche (environ 3 minutes)…\n")
    code = mettre_a_jour_une_seule_fois(forcer=True)
    if code == 0:
        print("\nRÉSULTAT : installé, et la première mise à jour a réussi. Il n'y a plus rien à faire.")
    else:
        print(f"\nRÉSULTAT : installé, mais la première mise à jour a échoué (détail ci-dessus et dans {JOURNAL}).")
    return code


def desinstaller() -> int:
    supprimer_tache()
    JETON.unlink(missing_ok=True)
    print(f"Tâche « {NOM_TACHE} » et jeton supprimés.")
    return 0


def menu() -> int:
    print("La mise à jour automatique est déjà installée sur ce PC.\n"
          "  1 : mettre à jour maintenant\n  2 : changer le jeton GitHub\n  3 : désinstaller\n  Entrée : quitter")
    choix = input("Votre choix : ").strip()
    if choix == "1":
        return mettre_a_jour_une_seule_fois(forcer=True)
    if choix == "2":
        jeton = demander_jeton()
        if jeton:
            enregistrer_jeton(jeton)
            print("Nouveau jeton enregistré.")
            return 0
        return 1
    if choix == "3":
        return desinstaller()
    return 0


def main() -> int:
    DOSSIER.mkdir(parents=True, exist_ok=True)
    if "--tache" in sys.argv:
        return mettre_a_jour_une_seule_fois(forcer="--forcer" in sys.argv)
    if "--desinstaller" in sys.argv:
        return desinstaller()
    if "--installer" in sys.argv:          # depuis un terminal : ni menu, ni pause à la fin
        try:
            return installer()
        except KeyboardInterrupt:
            return 1
    # Lancé par un double-clic : installation, ou menu si c'est déjà fait
    try:
        code = menu() if tache_installee() else installer()
    except (KeyboardInterrupt, EOFError):
        code = 1
    try:
        input("\nAppuyez sur Entrée pour fermer cette fenêtre.")
    except EOFError:
        pass
    return code


if __name__ == "__main__":
    sys.exit(main())
