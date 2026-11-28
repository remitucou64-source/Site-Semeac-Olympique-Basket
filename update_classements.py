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
            user_agent="Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/124.0.0.0 Safari/537.36",
            viewport={"width": 1280, "height": 900},
            locale="fr-FR"
        )
        page = context.new_page()

        print(f"1. Ouverture de la page club : {CLUB_URL}")
        page.goto(CLUB_URL, wait_until="domcontentloaded", timeout=60000)
        page.wait_for_timeout(4000)

        # Accepter les cookies si bannière Didomi / Axeptio / autre
        for btn_text in ["Tout accepter", "Accepter", "Continuer sans accepter", "J'accepte"]:
            try:
                btn = page.locator(f"button:has-text('{btn_text}')").first
                if btn.is_visible(timeout=1500):
                    btn.click()
                    page.wait_for_timeout(1000)
                    break
            except Exception:
                pass

        # Cliquer sur l'onglet Équipes / Compétitions / Engagements s'il existe
        for tab_name in ["Équipes", "Equipes", "Compétitions", "Competitions", "Engagements"]:
            try:
                tab = page.locator(f"button:has-text('{tab_name}'), a:has-text('{tab_name}'), [role='tab']:has-text('{tab_name}')").first
                if tab.is_visible(timeout=1500):
                    print(f"Clic sur l'onglet : {tab_name}")
                    tab.click()
                    page.wait_for_timeout(3000)
                    break
            except Exception:
                pass

        # Scroller un peu pour déclencher le chargement paresseux (lazy-load)
        page.mouse.wheel(0, 1500)
        page.wait_for_timeout(2000)

        # Lister tous les liens de la page pour repérer ceux des poules/compétitions
        all_links = page.locator("a").all()
        poule_urls = []
        seen_urls = set()

        for link in all_links:
            try:
                href = link.get_attribute("href")
                text = " ".join(link.inner_text().split())
                if not href:
                    continue
                full_url = href if href.startswith("http") else f"https://competitions.ffbb.com{href}"
                
                # On cible les URLs de compétitions / poules (en excluant la page club elle-même)
                if (
                    "competitions.ffbb.com" in full_url
                    and "/clubs/" not in full_url
                    and any(k in full_url for k in ["/competitions/", "/poule", "/phase", "/ligues/", "/comites/"])
                    and len(full_url.rstrip("/").split("/")) >= 6
                ):
                    if full_url not in seen_urls:
                        seen_urls.add(full_url)
                        poule_urls.append({"titre_brut": text, "url": full_url})
            except Exception:
                continue

        print(f"2. {len(poule_urls)} liens de compétitions trouvés :")
        for u in poule_urls:
            print(f"   - {u['titre_brut']} -> {u['url']}")

        # Visiter chaque poule pour extraire le classement
        for idx, item in enumerate(poule_urls):
            url = item["url"]
            print(f"\n3. [{idx+1}/{len(poule_urls)}] Analyse de : {url}")
            try:
                page.goto(url, wait_until="domcontentloaded", timeout=45000)
                page.wait_for_timeout(3500)

                # Cliquer sur l'onglet Classement si disponible
                try:
                    tab_cl = page.locator("button:has-text('Classement'), a:has-text('Classement'), [role='tab']:has-text('Classement')").first
                    if tab_cl.is_visible(timeout=2000):
                        tab_cl.click()
                        page.wait_for_timeout(2500)
                except Exception:
                    pass

                # Récupérer le nom de la compétition / équipe
                titre = item["titre_brut"]
                for selector in ["h1", "h2"]:
                    if page.locator(selector).count() > 0:
                        cand = " ".join(page.locator(selector).first.inner_text().split())
                        if cand and len(cand) > 3:
                            titre = cand
                            break

                # Lecture des lignes du tableau (table standard ou grille ARIA)
                rows = page.locator("table tbody tr, [role='row']").all()
                classement = []

                for row in rows:
                    cells = [ " ".join(c.inner_text().split()) for c in row.locator("td, [role='cell']").all() ]
                    if len(cells) >= 6:
                        rang = re.sub(r"\D", "", cells[0]) or cells[0]
                        equipe = cells[1]
                        # Ignorer l'en-tête si capturé
                        if not rang.isdigit() or "équipe" in equipe.lower():
                            continue
                        classement.append({
                            "rang": rang,
                            "equipe": equipe,
                            "pts": cells[2],
                            "j": cells[3],
                            "g": cells[4],
                            "p": cells[5],
                            "diff": cells[-1] if len(cells) > 6 else "",
                            "is_semeac": "semeac" in equipe.lower() or "séméac" in equipe.lower()
                        })

                if classement:
                    data["equipes"].append({
                        "categorie": titre,
                        "url_ffbb": url,
                        "classement": classement
                    })
                    print(f"   -> SUCCÈS : {len(classement)} équipes extraites pour '{titre}'")
                else:
                    print("   -> Aucun tableau détecté sur cette page.")

            except Exception as e:
                print(f"   -> Erreur : {e}")

        browser.close()

    with open(OUTPUT_FILE, "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False, indent=2)

    print(f"\nTerminé : {len(data['equipes'])} classements enregistrés.")

if __name__ == "__main__":
    scrape_ffbb_club()
