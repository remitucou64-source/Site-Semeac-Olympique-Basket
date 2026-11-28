import json
import re
from datetime import datetime
from playwright.sync_api import sync_playwright

URL_CLUB = "https://competitions.ffbb.com/ligues/occ/comites/0065/clubs/occ0065013"
FICHIER_DE_SORTIE = "classements.json"

def scrape_ffbb_club():
    donnees = {
        "updated_at": datetime.now().strftime("%d/%m/%Y à %H:%M"),
        "club": "Séméac Olympique Basket",
        "equipes": []
    }

    reponses_api = []

    with sync_playwright() as p:
        browser = p.chromium.launch(headless=True)
        context = browser.new_context(
            user_agent="Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/124.0.0.0 Safari/537.36",
            viewport={"width": 1440, "height": 900},
            locale="fr-FR"
        )
        page = context.new_page()

        # Intercepter toutes les réponses JSON chargées par la page FFBB
        def on_response(response):
            try:
                ct = response.headers.get("content-type", "")
                if "application/json" in ct or "/api/" in response.url or "_next/data" in response.url:
                    data = response.json()
                    reponses_api.append({"url": response.url, "data": data})
            except Exception:
                pass

        page.on("response", on_response)

        print(f"1. Ouverture de la page club : {URL_CLUB}")
        page.goto(URL_CLUB, wait_until="networkidle", timeout=60000)
        page.wait_for_timeout(4000)

        # Accepter les cookies si présent
        for btn_txt in ["Tout accepter", "Accepter", "Continuer sans accepter"]:
            try:
                btn = page.locator(f"button:has-text('{btn_txt}')").first
                if btn.is_visible(timeout=1500):
                    btn.click()
                    page.wait_for_timeout(1500)
                    break
            except Exception:
                pass

        # Cliquer sur les onglets possibles de la fiche club
        for onglet in ["Engagements", "Équipes", "Equipes", "Compétitions", "Competitions"]:
            try:
                el = page.get_by_text(onglet, exact=False).first
                if el.is_visible(timeout=1500):
                    print(f"   Clic sur l'onglet : {onglet}")
                    el.click()
                    page.wait_for_timeout(3000)
            except Exception:
                pass

        # Afficher le titre et un aperçu du texte visible pour diagnostic
        print("Titre page :", page.title())
        texte_page = page.inner_text("body")
        lignes_visibles = [l.strip() for l in texte_page.splitlines() if l.strip()]
        print("Aperçu texte visible :", " | ".join(lignes_visibles[:20]))

        # Chercher tous les liens ou attributs contenant un chemin FFBB
        html = page.content()
        chemins = set(re.findall(r'/(?:ligues|comites|competitions|engagements|poules)/[a-zA-Z0-9/_-]+', html))
        print(f"2. {len(chemins)} chemins FFBB détectés dans le DOM :", list(chemins)[:15])
        print(f"   {len(reponses_api)} réponses API JSON interceptées.")

        for rep in reponses_api:
            print("   API ->", rep["url"])

        # Filtrer les URLs d'engagements ou de poules
        urls_cibles = []
        for c in sorted(chemins):
            if ("/engagements/" in c or "/poules/" in c) and "occ0065013" not in c.rstrip("/"):
                urls_cibles.append("https://competitions.ffbb.com" + c)

        print(f"3. {len(urls_cibles)} URLs d'engagements/poules retenues.")

        for url_eng in urls_cibles:
            try:
                print(f"   -> Analyse de : {url_eng}")
                page.goto(url_eng, wait_until="networkidle", timeout=45000)
                page.wait_for_timeout(2500)

                try:
                    cl_tab = page.get_by_text("Classement", exact=False).first
                    if cl_tab.is_visible(timeout=2000):
                        cl_tab.click()
                        page.wait_for_timeout(2000)
                except Exception:
                    pass

                lignes = page.eval_on_selector_all(
                    "table tr",
                    "rows => rows.map(r => Array.from(r.querySelectorAll('th, td')).map(c => c.innerText.trim()))"
                )
                lignes_valides = [r for r in lignes if len(r) >= 4 and r[0].isdigit()]
                if lignes_valides:
                    titre = page.locator("h1, h2").first.inner_text().strip() or page.title()
                    classement_equipe = []
                    for r in lignes_valides:
                        classement_equipe.append({
                            "pos": r[0],
                            "equipe": r[1],
                            "pts": r[2] if len(r) > 2 else "-",
                            "j": r[3] if len(r) > 3 else "-",
                            "g": r[4] if len(r) > 4 else "-",
                            "p": r[5] if len(r) > 5 else "-"
                        })
                    donnees["equipes"].append({
                        "categorie": titre,
                        "url": page.url,
                        "classement": classement_equipe
                    })
                    print(f"      OK : {len(classement_equipe)} équipes extraites pour {titre}")
            except Exception as e:
                print(f"      Erreur sur {url_eng} : {e}")

        browser.close()

    with open(FICHIER_DE_SORTIE, "w", encoding="utf-8") as f:
        json.dump(donnees, f, ensure_ascii=False, indent=2)

    print(f"4. Terminé : {len(donnees['equipes'])} classements enregistrés.")

if __name__ == "__main__":
    scrape_ffbb_club()
