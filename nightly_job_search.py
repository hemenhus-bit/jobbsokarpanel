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
Utbildning: Rektorsprogrammet (Karlstads universitet 2022-2024), Förskollärarexamen (Stockholms universitet och Linköpings universitet 2009-2012).
Kärnkompetenser: Strategiskt och pedagogiskt ledarskap, personal- och arbetsmiljöansvar,
budget- och ekonomistyrning, systematiskt kvalitetsarbete, verksamhets- och förändringsutveckling,
skoljuridik och myndighetsutövning samt styrning i politiskt styrd organisation.
Önskad geografi: Hela Östergötlands län (utgår från Linköping/Vreta kloster) samt relevanta hybrid- och distansjobb i Sverige.
"""

SEARCH_QUERIES = [
    "rektor",
    "biträdande rektor",
    "verksamhetschef skola",
    "verksamhetschef förskola",
    "områdeschef skola",
    "områdeschef utbildning",
    "enhetschef utbildning",
    "verksamhetsutvecklare skola",
    "kvalitetsstrateg skola",
    "kvalitetsledare skola",
    "utvecklingsledare förskola",
    "utbildningsledare",
    "utredare skola",
    "undervisningsråd",
    "ombudsman skola",
    "förhandlare skola",
]

# Alla 13 kommuner i Östergötlands län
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
                        "beskrivning": ((hit.get("description") or {}).get("text") or "")[:2500],
                    }
            except Exception as e:
                print(f"Varning vid Platsbanken-sökning '{q}': {e}")

    return list(found.values())


def fetch_web_jobs():
    """Hämtar färska svenska annonser från LinkedIn, Offentliga jobb och Indeed via SerpApi."""
    if not SERPAPI_KEY:
        print("Ingen SERPAPI_KEY angiven – hoppar över externa jobbsajter.")
        return []

    site_filter = "(site:se.linkedin.com/jobs OR site:offentligajobb.se OR site:se.indeed.com)"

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
            "tbs": "qdr:m",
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
                        "beskrivning": snippet[:2500],
                    }
        except Exception as e:
            print(f"Varning vid webbsökning '{q}': {e}")

    return list(found.values())


def call_gemini_json(client, prompt, temperature=0.3):
    """Anropar Gemini med automatiskt nytt försök vid tillfällig överbelastning (503)."""
    for attempt in range(1, 5):
        try:
            response = client.models.generate_content(
                model="gemini-3.5-flash-lite",
                contents=prompt,
                config=types.GenerateContentConfig(
                    response_mime_type="application/json",
                    temperature=temperature,
                ),
            )
            return json.loads(response.text)
        except Exception as e:
            wait_sec = attempt * 8
            print(f"Varning vid Gemini-anrop (försök {attempt}/4): {e}")
            if attempt < 4:
                print(f"Väntar {wait_sec} sekunder och försöker igen...")
                time.sleep(wait_sec)
    return None


def score_jobs_with_gemini(client, jobs):
    """Betygsätter annonserna 1-5 mot profilen i omgångar om 25."""
    if not jobs:
        return []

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
                "beskrivning": j["beskrivning"][:1500],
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
        scores = call_gemini_json(client, prompt, temperature=0.2)
        if scores:
            for item in scores:
                score_map[item["external_id"]] = item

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
                "beskrivning": j["beskrivning"],
                "betyg": betyg,
                "motivering": s["motivering"].strip(),
                "status": "Ny",
                "anteckning": "",
            })

    ranked.sort(key=lambda x: x["betyg"], reverse=True)
    return ranked[:20]


def generate_missing_drafts(supabase, client):
    """Skapar anpassat personligt brev & CV-tips för toppmatchningar (betyg 4-5) som ännu saknar utkast."""
    res = (
        supabase.table("jobs")
        .select("id, titel, arbetsgivare, ort, motivering, beskrivning, personligt_brev")
        .gte("betyg", 4)
        .execute()
    )

    pending = [
        row for row in (res.data or [])
        if not (row.get("personligt_brev") or "").strip()
    ][:15]  # Max 15 per körning så skriptet går snabbt

    if not pending:
        print("Alla toppmatchningar har redan personligt brev och CV-anpassning.")
        return

    print(f"Skapar anpassat personligt brev & CV-förslag för {len(pending)} toppmatchningar...")

    for job in pending:
        ad_text = (job.get("beskrivning") or "").strip() or (job.get("motivering") or "")
        prompt = f"""
Du är en erfaren karriärcoach inom svensk skola och offentlig sektor.
Skriv två skräddarsydda texter på naturlig, varm och professionell svenska för kandidaten nedan, direkt anpassade till den utannonserade tjänsten.

KANDIDATPROFIL:
{PROFILE}

UTANNONSERAD TJÄNST:
Titel: {job.get("titel")}
Arbetsgivare: {job.get("arbetsgivare")}
Ort: {job.get("ort")}
Annonstext / info: {ad_text}

Svara ENDAST med ett JSON-objekt med exakt två nycklar:
1. "personligt_brev": Ett komplett, välskrivet personligt brev (ca 250–320 ord) med hälsningsfras, 3–4 tydliga stycken som kopplar kandidatens erfarenhet direkt till tjänsten, och en professionell avslutning. Undvik klyschor.
2. "cv_anpassning": En strukturerad guide i ren text (använd radbrytningar och punktlistor med •) som innehåller:
   - RUBRIK & PROFILTEXT: En färdig, skräddarsydd sammanfattning (3–4 meningar) att lägga högst upp i CV:t för just den här tjänsten.
   - LYFT FRAM EXTRA: 4 konkreta punkter/erfarenheter från kandidatens bakgrund att betona i CV:t.
   - NYCKELORD ATT FÅ MED: 6–8 viktiga nyckelord från annonsen/rollen att väva in i CV:t.
"""
        result = call_gemini_json(client, prompt, temperature=0.4)
        if result and result.get("personligt_brev"):
            supabase.table("jobs").update({
                "personligt_brev": str(result.get("personligt_brev", "")).strip(),
                "cv_anpassning": str(result.get("cv_anpassning", "")).strip(),
            }).eq("id", job["id"]).execute()
            print(f"  ✓ Sparade utkast för: {job.get('titel')}")
            time.sleep(1)


def main():
    supabase = create_client(SUPABASE_URL, SUPABASE_SERVICE_KEY)
    gemini_client = genai.Client(api_key=GEMINI_API_KEY)

    print("Hämtar annonser från Platsbanken (hela Östergötland + distans)...")
    pb_jobs = fetch_platsbanken_jobs()
    print(f"Hittade {len(pb_jobs)} annonser på Platsbanken.")

    print("Hämtar annonser från LinkedIn, Offentliga jobb och Indeed (via SerpApi)...")
    web_jobs = fetch_web_jobs()
    print(f"Hittade {len(web_jobs)} träffar via externa jobbsajter.")

    all_jobs = []
    seen_pairs = set()
    for j in pb_jobs + web_jobs:
        pair = (j["titel"].lower(), j["arbetsgivare"].lower())
        if pair not in seen_pairs:
            seen_pairs.add(pair)
            all_jobs.append(j)

    if all_jobs:
        existing = supabase.table("jobs").select("external_id").execute()
        existing_ids = {row["external_id"] for row in existing.data}
        new_jobs = [j for j in all_jobs if j["external_id"] not in existing_ids]
        print(f"{len(new_jobs)} nya annonser efter dubblettkontroll.")

        if new_jobs:
            print("Betygsätter med Gemini...")
            top_jobs = score_jobs_with_gemini(gemini_client, new_jobs)
            print(f"Sparar {len(top_jobs)} toppmatchningar i Supabase...")
            if top_jobs:
                supabase.table("jobs").upsert(top_jobs, on_conflict="external_id").execute()
            else:
                print("Inga nya annonser nådde betyg 3 eller högre.")

    # Skapa personligt brev och CV-anpassning för alla toppmatchningar (4–5) som saknar utkast
    generate_missing_drafts(supabase, gemini_client)
    print("Klart!")


if __name__ == "__main__":
    main()
