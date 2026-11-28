import json
import re
from datetime import datetime
from playwright.sync_api import sync_playwright

CLUB_URL = "https://competitions.ffbb.com/ligues/occ/comites/0065/clubs/occ0065013"
OUTPUT_FILE = "classements.json"

def scrape_ffbb_club():
    data = {
        "updated_at": datetime.now().strftime("%d/%m/%Y à %H:%M"),
        "club": "Séméac Olympique Basket",
        "equipes": []
    }

    with sync_playwright() as p:
        browser = p.chromium.launch(headless=True)
        context = browser.new_context(
            user_agent="Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36"
        )
        page = context.new_page()

        print(f"Ouverture de la page club : {CLUB_URL}")
        page.goto(CLUB_URL, wait_until="networkidle", timeout=60000)
        page.wait_for_timeout(3000)

        # Accepter les cookies si une bannière apparaît
        try:
            page.locator("button:has-text('Accepter'), button:has-text('Tout accepter')").first.click(timeout=3000)
        except Exception:
            pass

        # Récupération des liens vers les compétitions / poules du club
        links = page.locator("a[href*='/competitions/']").all()
        poule_urls = []
        seen_urls = set()

        for link in links:
            href = link.get_attribute("href")
            text = link.inner_text().strip()
            if href and ("poule" in href or "classement" in href or "/competitions/" in href):
                full_url = href if href.startswith("http") else f"https://competitions.ffbb.com{href}"
                # On évite les doublons et les liens génériques
                if full_url not in seen_urls and len(full_url.split("/")) > 6:
                    seen_urls.add(full_url)
                    poule_urls.append({"titre_brut": text, "url": full_url})

        print(f"{len(poule_urls)} liens de compétitions détectés.")

        for idx, item in enumerate(poule_urls):
            url = item["url"]
            print(f"[{idx+1}/{len(poule_urls)}] Analyse de : {url}")
            try:
                page.goto(url, wait_until="networkidle", timeout=45000)
                page.wait_for_timeout(2500)

                # Cliquer sur l'onglet "Classement" s'il n'est pas actif par défaut
                try:
                    tab_classement = page.locator("button:has-text('Classement'), a:has-text('Classement')").first
                    if tab_classement.is_visible():
                        tab_classement.click()
                        page.wait_for_timeout(2000)
                except Exception:
                    pass

                # Récupérer le titre officiel de la compétition / catégorie
                h1_text = ""
                if page.locator("h1").count() > 0:
                    h1_text = page.locator("h1").first.inner_text().strip()
                nom_categorie = h1_text if h1_text else (item["titre_brut"] or f"Équipe {idx+1}")

                # Extraire les lignes du tableau de classement
                rows = page.locator("table tbody tr").all()
                classement = []

                for row in rows:
                    cells = [c.inner_text().strip() for c in row.locator("td").all()]
                    # Filtrer les lignes vides ou séparateurs
                    if len(cells) >= 6:
                        # Structure standard FFBB : Rang | Équipe | Pts | J | G | P | ...
                        rang = re.sub(r"\D", "", cells[0]) or cells[0]
                        equipe = cells[1].replace("\n", " ").strip()
                        pts = cells[2]
                        joues = cells[3]
                        gagnes = cells[4]
                        perdus = cells[5]
                        diff = cells[-1] if len(cells) > 6 else ""

                        classement.append({
                            "rang": rang,
                            "equipe": equipe,
                            "pts": pts,
                            "j": joues,
                            "g": gagnes,
                            "p": perdus,
                            "diff": diff,
                            "is_semeac": "semeac" in equipe.lower() or "séméac" in equipe.lower()
                        })

                if classement:
                    data["equipes"].append({
                        "categorie": nom_categorie,
                        "url_ffbb": url,
                        "classement": classement
                    })
                    print(f"  -> OK ({len(classement)} équipes récupérées)")
                else:
                    print("  -> Aucun tableau de classement trouvé sur cette page.")

            except Exception as e:
                print(f"  -> Erreur sur {url} : {e}")

        browser.close()

    with open(OUTPUT_FILE, "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False, indent=2)

    print(f"Terminé ! Fichier {OUTPUT_FILE} généré avec {len(data['equipes'])} classements.")

if __name__ == "__main__":
    scrape_ffbb_club()
