import json
import os
from datetime import datetime, timedelta, timezone
import requests
from supabase import create_client
from google import genai
from google.genai import types

# --- KONFIGURATION ---
SUPABASE_URL = os.environ["SUPABASE_URL"]
SUPABASE_SERVICE_KEY = os.environ["SUPABASE_SERVICE_KEY"]
GEMINI_API_KEY = os.environ["GEMINI_API_KEY"]

PROFILE = """
Sökta roller: Rektor (förskola/skola), biträdande rektor, enhetschef/verksamhetschef
inom utbildning eller offentlig förvaltning, kvalitetsledare eller utvecklingsledare inom skolsektorn.
Erfarenhet: Över 15 år inom förskolans verksamhet, varav 5 år som rektor i kommunal förskola
med personal-, budget- och arbetsmiljöansvar för 35 medarbetare.
Utbildning: Rektorsprogrammet (Karlstads universitet 2022-2024), Förskollärarexamen (2009-2012).
Kärnkompetenser: Strategiskt och pedagogiskt ledarskap, personal- och arbetsmiljöansvar,
budget- och ekonomistyrning, systematiskt kvalitetsarbete, verksamhets- och förändringsutveckling,
skoljuridik och myndighetsutövning samt styrning i politiskt styrd organisation.
Önskad geografi: Linköping, Norrköping, Motala samt distansjobb i Sverige.
"""

SEARCH_QUERIES = [
    "rektor",
    "biträdande rektor",
    "enhetschef utbildning",
    "verksamhetschef förskola",
    "kvalitetsledare skola",
    "utvecklingsledare förskola",
]

# Kommunkoder: Linköping (0580), Norrköping (0581), Motala (0583)
MUNICIPALITIES = ["0580", "0581", "0583"]


def fetch_platsbanken_jobs():
    """Hämtar annonser publicerade senaste 24 timmarna från Arbetsförmedlingens JobSearch API."""
    published_after = (datetime.now(timezone.utc) - timedelta(hours=24)).strftime("%Y-%m-%dT%H:%M:%S")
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

    return list(found.values())


def score_jobs_with_gemini(jobs):
    """Betygsätter annonserna 1-5 mot profilen och returnerar strukturerad JSON."""
    if not jobs:
        return []

    client = genai.Client(api_key=GEMINI_API_KEY)
    compact_jobs = [
        {
            "external_id": j["external_id"],
            "titel": j["titel"],
            "arbetsgivare": j["arbetsgivare"],
            "ort": j["ort"],
            "beskrivning": j["beskrivning"],
        }
        for j in jobs
    ]

    prompt = f"""
Du är en rekryteringsassistent. Bedöm hur väl varje jobbannons nedan matchar kandidatens profil.
Ge varje jobb ett betyg 1-5 (5 = perfekt matchning) och en kort motivering på exakt en mening på svenska.

KANDIDATPROFIL:
{PROFILE}

ANNONSER:
{json.dumps(compact_jobs, ensure_ascii=False)}

Svara ENDAST med en JSON-lista med objekt på formen:
[{{"external_id": "...", "betyg": 4, "motivering": "..."}}]
"""

    response = client.models.generate_content(
        model="gemini-2.5-flash",
        contents=prompt,
        config=types.GenerateContentConfig(
            response_mime_type="application/json",
            temperature=0.2,
        ),
    )

    scores = json.loads(response.text)
    score_map = {item["external_id"]: item for item in scores}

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
    return ranked[:10]


def main():
    supabase = create_client(SUPABASE_URL, SUPABASE_SERVICE_KEY)

    print("Hämtar annonser från Platsbanken...")
    jobs = fetch_platsbanken_jobs()
    print(f"Hittade {len(jobs)} unika annonser senaste dygnet.")

    if not jobs:
        print("Inga nya träffar.")
        return

    existing = supabase.table("jobs").select("external_id").execute()
    existing_ids = {row["external_id"] for row in existing.data}
    new_jobs = [j for j in jobs if j["external_id"] not in existing_ids]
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
