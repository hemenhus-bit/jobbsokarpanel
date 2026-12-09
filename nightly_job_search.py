import hashlib
import json
import os
import time
from datetime import datetime, timedelta, timezone
import requests
from supabase import create_client
from google import genai
from google.genai import types

# --- KONFIGURATION ---
SUPABASE_URL = os.environ["SUPABASE_URL"]
SUPABASE_SERVICE_KEY = os.environ["SUPABASE_SERVICE_KEY"]
GEMINI_API_KEY = os.environ["GEMINI_API_KEY"]
SERPAPI_KEY = os.environ.get("SERPAPI_KEY", "").strip()

PROFILE = """
Sökta roller:
- Verksamhetschef eller områdeschef (leder andra rektorer, strategiskt arbete med budget, kvalitet och styrning i kommun eller hos fristående huvudman).
- Rektor (förskola, grundskola eller anpassad grundskola) och biträdande rektor.
- Enhetschef inom utbildning eller offentlig förvaltning.
- Verksamhetsutvecklare, kvalitetsstrateg, kvalitetsledare eller utvecklingsledare på förvaltningsnivå (skolutveckling, analys, uppföljning).
- Utbildningsledare på yrkeshögskola (YH) eller vuxenutbildning (planering, kvalitet, samverkan med arbetsliv och anordnare).
- Utredare eller undervisningsråd på myndigheter som Skolverket, Skolinspektionen och SPSM (tillsyn, nationella uppdrag, stödmaterial, policyutveckling).
- Ombudsman eller förhandlare hos fackförbund eller arbetsgivarorganisationer som Sveriges Skolledare, Sveriges Lärare, Almega och SKR.

Erfarenhet: Över 15 år inom förskolans verksamhet, varav 5 år som rektor i kommunal förskola
med personal-, budget- och arbetsmiljöansvar för 35 medarbetare.
Utbildning: Rektorsprogrammet (Karlstads universitet 2022-2024), Förskollärarexamen (2009-2012).
Kärnkompetenser: Strategiskt och pedagogiskt ledarskap, personal- och arbetsmiljöansvar,
budget- och ekonomistyrning, systematiskt kvalitetsarbete, verksamhets- och förändringsutveckling,
skoljuridik och myndighetsutövning samt styrning i politiskt styrd organisation.
Önskad geografi: Hela Östergötlands län samt relevanta hybrid- och distansjobb i Sverige.
"""

SEARCH_QUERIES = [
    "rektor förskola",
    "biträdande rektor",
    "verksamhetschef",
    "verksamhetschef förskola",
    "områdeschef skola",
    "områdeschef utbildning",
    "enhetschef utbildning",
    "verksamhetsutvecklare ",
    "kvalitetsstrateg skola",
    "kvalitetsledare skola",
    "utvecklingsledare förskola",
    "utbildningsledare",
    "verksamhetschef",
    "undervisningsråd",
    "ombudsman skola",
    "förhandlare skola",
]

# Alla 13 kommuner i Östergötlands län:
# Ödeshög (0509), Ydre (0512), Kinda (0513), Boxholm (0560), Åtvidaberg (0561),
# Finspång (0562), Valdemarsvik (0563), Linköping (0580), Norrköping (0581),
# Söderköping (0582), Motala (0583), Vadstena (0584), Mjölby (0586)
MUNICIPALITIES = [
    "0509", "0512", "0513", "0560", "0561", "0562", "0563",
    "0580", "0581", "0582", "0583", "0584", "0586",
]


def fetch_platsbanken_jobs():
    """Hämtar annonser publicerade senaste 14 dagarna från Arbetsförmedlingens JobSearch API."""
    published_after = (datetime.now(timezone.utc) - timedelta(days=14)).strftime("%Y-%m-%dT%H:%M:%S")
    url = "https://jobsearch.api.jobtechdev.se/search"
    found = {}

    for q in SEARCH_QUERIES:
        params_local = {
            "q": q,
            "municipality": MUNICIPALITIES,
            "published-after": published_after,
            "limit": 20,
        }
        params_remote = {
            "q": f"{q} distans",
            "published-after": published_after,
            "limit": 10,
        }

        for params in (params_local, params_remote):
            try:
                resp = requests.get(url, params=params, timeout=20)
                resp.raise_for_status()
                for hit in resp.json().get("hits", []):
                    job_id = str(hit.get("id"))
                    if job_id in found:
                        continue
                    deadline = hit.get("application_deadline")
                    found[job_id] = {
                        "external_id": f"pb_{job_id}",
                        "titel": hit.get("headline", "").strip(),
                        "arbetsgivare": (hit.get("employer") or {}).get("name", "Okänd arbetsgivare").strip(),
                        "ort": (hit.get("workplace_address") or {}).get("municipality") or "Distans / Sverige",
                        "lank": hit.get("webpage_url") or f"https://arbetsformedlingen.se/platsbanken/annonser/{job_id}",
                        "sista_ansokningsdag": deadline[:10] if deadline else None,
                        "beskrivning": ((hit.get("description") or {}).get("text") or "")[:1500],
                    }
            except Exception as e:
                print(f"Varning vid Platsbanken-sökning '{q}': {e}")

    return list(found.values())


def fetch_web_jobs():
    """Hämtar färska svenska annonser från LinkedIn, Offentliga jobb och Indeed via SerpApi (Google Search)."""
    if not SERPAPI_KEY:
        print("Ingen SERPAPI_KEY angiven – hoppar över externa jobbsajter.")
        return []

    site_filter = "(site:se.linkedin.com/jobs OR site:offentligajobb.se OR site:se.indeed.com)"

    # 8 breda sökningar/vardag (~176/månad) inom gratisgränsen på 250/månad
    web_queries = [
        ("rektor Östergötland", "Östergötland"),
        ("(verksamhetschef OR områdeschef) (skola OR förskola OR utbildning) Östergötland", "Östergötland"),
        ("(verksamhetsutvecklare OR kvalitetsstrateg) skola Östergötland", "Östergötland"),
        ("utbildningsledare (YH OR vuxenutbildning) Östergötland", "Östergötland"),
        ("(utredare OR undervisningsråd) (Skolverket OR Skolinspektionen OR SPSM)", "Sverige / Distans"),
        ("(ombudsman OR förhandlare) skola Sverige", "Sverige / Distans"),
        ("utbildningsledare distans Sverige", "Distans / Sverige"),
        ("(kvalitetsstrateg OR utvecklingsledare) skola distans Sverige", "Distans / Sverige"),
    ]

    found = {}
    url = "https://serpapi.com/search.json"

    for q, default_location in web_queries:
        params = {
            "engine": "google",
            "q": f"{site_filter} {q}",
            "hl": "sv",
            "gl": "se",
            "tbs": "qdr:m",  # Endast träffar från senaste månaden
            "num": 10,
            "api_key": SERPAPI_KEY,
        }
        try:
            resp = requests.get(url, params=params, timeout=20)
            resp.raise_for_status()
            for hit in resp.json().get("organic_results", []):
                title = (hit.get("title") or "").strip()
                link = (hit.get("link") or "").strip()
                snippet = (hit.get("snippet") or "").strip()
                source = (hit.get("source") or "Extern annons").strip()

                if not title or not link:
                    continue

                short_hash = hashlib.md5(link.encode("utf-8")).hexdigest()[:16]
                ext_id = f"web_{short_hash}"

                if ext_id not in found:
                    found[ext_id] = {
                        "external_id": ext_id,
                        "titel": title,
                        "arbetsgivare": source,
                        "ort": default_location,
                        "lank": link,
                        "sista_ansokningsdag": None,
                        "beskrivning": snippet[:1500],
                    }
        except Exception as e:
            print(f"Varning vid webbsökning '{q}': {e}")

    return list(found.values())


def score_jobs_with_gemini(jobs):
    """Betygsätter annonserna 1-5 mot profilen i omgångar om 25, med automatiskt nytt försök vid 503."""
    if not jobs:
        return []

    client = genai.Client(api_key=GEMINI_API_KEY)
    score_map = {}
    batch_size = 25

    for i in range(0, len(jobs), batch_size):
        batch = jobs[i:i + batch_size]
        compact_jobs = [
            {
                "external_id": j["external_id"],
                "titel": j["titel"],
                "arbetsgivare": j["arbetsgivare"],
                "ort": j["ort"],
                "beskrivning": j["beskrivning"],
            }
            for j in batch
        ]

        prompt = f"""
Du är en rekryteringsassistent. Bedöm hur väl varje jobbannons nedan matchar kandidatens profil.
Ge varje jobb ett betyg 1-5 (5 = perfekt matchning) och en kort motivering på exakt en mening på svenska.
Var noggrann med att ge betyg 1-2 till sidor som bara är generella söksidor/listor (inte en specifik tjänst) eller helt irrelevanta roller.

KANDIDATPROFIL:
{PROFILE}

ANNONSER:
{json.dumps(compact_jobs, ensure_ascii=False)}

Svara ENDAST med en JSON-lista med objekt på formen:
[{{"external_id": "...", "betyg": 4, "motivering": "..."}}]
"""

        for attempt in range(1, 5):
            try:
                response = client.models.generate_content(
                    model="gemini-3.5-flash-lite",
                    contents=prompt,
                    config=types.GenerateContentConfig(
                        response_mime_type="application/json",
                        temperature=0.2,
                    ),
                )
                scores = json.loads(response.text)
                for item in scores:
                    score_map[item["external_id"]] = item
                break
            except Exception as e:
                wait_sec = attempt * 8
                print(f"Varning vid Gemini-betygsättning (omgång {i // batch_size + 1}, försök {attempt}/4): {e}")
                if attempt < 4:
                    print(f"Väntar {wait_sec} sekunder och försöker igen...")
                    time.sleep(wait_sec)

    ranked = []
    for j in jobs:
        s = score_map.get(j["external_id"])
        if not s:
            continue
        betyg = int(s["betyg"])
        if betyg >= 3:
            ranked.append({
                "external_id": j["external_id"],
                "titel": j["titel"],
                "arbetsgivare": j["arbetsgivare"],
                "ort": j["ort"],
                "lank": j["lank"],
                "sista_ansokningsdag": j["sista_ansokningsdag"],
                "betyg": betyg,
                "motivering": s["motivering"].strip(),
                "status": "Ny",
                "anteckning": "",
            })

    ranked.sort(key=lambda x: x["betyg"], reverse=True)
    return ranked[:20]


def main():
    supabase = create_client(SUPABASE_URL, SUPABASE_SERVICE_KEY)

    print("Hämtar annonser från Platsbanken (hela Östergötland + distans)...")
    pb_jobs = fetch_platsbanken_jobs()
    print(f"Hittade {len(pb_jobs)} annonser på Platsbanken.")

    print("Hämtar annonser från LinkedIn, Offentliga jobb och Indeed (via SerpApi)...")
    web_jobs = fetch_web_jobs()
    print(f"Hittade {len(web_jobs)} träffar via externa jobbsajter.")

    # Slå ihop och ta bort dubbletter på titel + arbetsgivare
    all_jobs = []
    seen_pairs = set()
    for j in pb_jobs + web_jobs:
        pair = (j["titel"].lower(), j["arbetsgivare"].lower())
        if pair not in seen_pairs:
            seen_pairs.add(pair)
            all_jobs.append(j)

    if not all_jobs:
        print("Inga nya träffar.")
        return

    existing = supabase.table("jobs").select("external_id").execute()
    existing_ids = {row["external_id"] for row in existing.data}
    new_jobs = [j for j in all_jobs if j["external_id"] not in existing_ids]
    print(f"{len(new_jobs)} nya annonser efter dubblettkontroll.")

    if not new_jobs:
        return

    print("Betygsätter med Gemini...")
    top_jobs = score_jobs_with_gemini(new_jobs)
    print(f"Sparar {len(top_jobs)} toppmatchningar i Supabase...")

    if top_jobs:
        supabase.table("jobs").upsert(top_jobs, on_conflict="external_id").execute()
        print("Klart!")
    else:
        print("Inga annonser nådde betyg 3 eller högre.")


if __name__ == "__main__":
    main()
