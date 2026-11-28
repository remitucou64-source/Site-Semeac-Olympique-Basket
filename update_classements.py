import json
import urllib.request
from datetime import datetime

CODE_CLUB = "occ0065013"
FICHIER_DE_SORTIE = "classements.json"

HEADERS = {
    "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36",
    "Accept": "application/json",
    "Origin": "https://competitions.ffbb.com",
    "Referer": "https://competitions.ffbb.com/"
}

def get_json(url):
    req = urllib.request.Request(url, headers=HEADERS)
    with urllib.request.urlopen(req, timeout=20) as resp:
        return json.loads(resp.read().decode("utf-8"))

def scrape_ffbb_api():
    donnees = {
        "updated_at": datetime.now().strftime("%d/%m/%Y à %H:%M"),
        "club": "Séméac Olympique Basket",
        "equipes": []
    }

    url_organisme = f"https://api-competitions.ffbb.com/items/organismes?filter[code][_eq]={CODE_CLUB}&fields=id,nom,code,engagements.id,engagements.nom,engagements.idCompetition.nom,engagements.idPoule.id,engagements.idPoule.nom"
    print("1. Appel API FFBB Organisme...")
    res = get_json(url_organisme)
    items = res.get("data", [])

    if not items:
        print("Aucun organisme trouvé via l'API.")
        with open(FICHIER_DE_SORTIE, "w", encoding="utf-8") as f:
            json.dump(donnees, f, ensure_ascii=False, indent=2)
        return

    engagements = items[0].get("engagements", [])
    print(f"2. {len(engagements)} engagements trouvés pour {items[0].get('nom')}.")

    poules_vues = set()
    for eng in engagements:
        poule = eng.get("idPoule") or {}
        poule_id = poule.get("id")
        if not poule_id or poule_id in poules_vues:
            continue
        poules_vues.add(poule_id)

        comp = (eng.get("idCompetition") or {}).get("nom", "")
        nom_equipe = eng.get("nom", "Équipe")
        titre = f"{comp} - {poule.get('nom', '')}".strip(" -") or nom_equipe

        try:
            url_poule = f"https://api-competitions.ffbb.com/items/classements?filter[idPoule][_eq]={poule_id}&fields=position,points,matchJoues,gagnes,perdus,idOrganisme.nom,nomEquipe&sort=position"
            cl_data = get_json(url_poule).get("data", [])
            if cl_data:
                classement = []
                for row in cl_data:
                    eq_nom = row.get("nomEquipe") or (row.get("idOrganisme") or {}).get("nom", "Équipe")
                    classement.append({
                        "pos": str(row.get("position", "-")),
                        "equipe": eq_nom,
                        "pts": str(row.get("points", "-")),
                        "j": str(row.get("matchJoues", "-")),
                        "g": str(row.get("gagnes", "-")),
                        "p": str(row.get("perdus", "-"))
                    })
                donnees["equipes"].append({
                    "categorie": titre,
                    "url": f"https://competitions.ffbb.com/ligues/occ/comites/0065/clubs/{CODE_CLUB}",
                    "classement": classement
                })
                print(f"   OK : {titre} ({len(classement)} équipes)")
        except Exception as e:
            print(f"   Erreur poule {poule_id} : {e}")

    with open(FICHIER_DE_SORTIE, "w", encoding="utf-8") as f:
        json.dump(donnees, f, ensure_ascii=False, indent=2)

    print(f"3. Terminé : {len(donnees['equipes'])} classements enregistrés.")

if __name__ == "__main__":
    scrape_ffbb_api()
