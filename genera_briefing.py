import html
import os
import re
import sys
import time
from datetime import datetime, timedelta, timezone
from glob import glob
from zoneinfo import ZoneInfo

import feedparser
import markdown
import requests

ROMA = ZoneInfo("Europe/Rome")
ORE_INDIETRO = 28
MAX_PER_FEED = 8
MAX_NEWS = 220
MODELLI = ["gemini-flash-latest", "gemini-3.6-flash", "gemini-3.5-flash", "gemini-2.5-flash"]
UA = {"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/124.0 Safari/537.36"}
GIORNI = ["lunedì", "martedì", "mercoledì", "giovedì", "venerdì", "sabato", "domenica"]

with open("prompt.txt", encoding="utf-8") as f:
    PROMPT = f.read()

PAGINA = """<!DOCTYPE html>
<html lang="it"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1, viewport-fit=cover">
<meta name="apple-mobile-web-app-capable" content="yes">
<meta name="apple-mobile-web-app-title" content="Briefing">
<title>Briefing {{DATA}}</title>
<style>
:root{color-scheme:light dark;--bg:#fff;--tx:#1a1a1a;--ac:#0b57d0;--bd:#ddd;--mut:#667085}
@media(prefers-color-scheme:dark){:root{--bg:#121212;--tx:#e8e8e8;--ac:#8ab4f8;--bd:#333;--mut:#9aa3af}}
body{margin:0;padding:16px;background:var(--bg);color:var(--tx);font:17px/1.55 -apple-system,system-ui,sans-serif;max-width:700px;margin:auto}
h1{font-size:1.3em;margin:.2em 0}
h2{font-size:1.1em;margin-top:1.8em;padding-top:.8em;border-top:1px solid var(--bd)}
a{color:var(--ac)} ul{padding-left:1.1em} li{margin-bottom:.6em}
.sub,.nota{font-size:.8em;color:var(--mut)}
</style></head><body>
<h1>Briefing del {{DATA}}</h1>
<div class="sub">Aggiornato alle {{ORA}}</div>
{{CORPO}}
{{ARCHIVIO}}
<p class="nota">Generato automaticamente da un'IA a partire da feed RSS pubblici: può contenere errori. Contenuto informativo e didattico, non è consulenza finanziaria. Verifica sempre le fonti.</p>
</body></html>"""


def pulisci(testo, massimo):
    testo = re.sub(r"<[^>]+>", " ", testo or "")
    return html.unescape(re.sub(r"\s+", " ", testo)).strip()[:massimo]


def leggi_news():
    limite = datetime.now(timezone.utc) - timedelta(hours=ORE_INDIETRO)
    sezione, visti, righe = "Generale", set(), []
    with open("feeds.txt", encoding="utf-8") as f:
        elenco = [r.strip() for r in f if r.strip()]
    for url in elenco:
        if url.startswith("["):
            sezione = url.strip("[]")
            continue
        try:
            r = requests.get(url, headers=UA, timeout=25)
            r.raise_for_status()
            feed = feedparser.parse(r.content)
        except Exception as e:
            print(f"[SALTATO] {url} -> {type(e).__name__}")
            continue
        fonte = pulisci(feed.feed.get("title", ""), 40) or url
        trovate = 0
        for v in feed.entries:
            data = v.get("published_parsed") or v.get("updated_parsed")
            quando = ""
            if data:
                dt = datetime(*data[:6], tzinfo=timezone.utc)
                if dt < limite:
                    continue
                quando = dt.astimezone(ROMA).strftime("%d/%m %H:%M")
            titolo = pulisci(v.get("title", ""), 200)
            chiave = titolo.lower()[:80]
            if not titolo or chiave in visti:
                continue
            visti.add(chiave)
            righe.append(f"- [{fonte} | {sezione}] ({quando}) {titolo} | {pulisci(v.get('summary', ''), 350)} | {v.get('link', '')}")
            trovate += 1
            if trovate >= MAX_PER_FEED:
                break
        print(f"[OK] {fonte}: {trovate} notizie")
    righe = righe[:MAX_NEWS]
    return "\n".join(righe), len(righe)


def chiedi_gemini(prompt, chiave):
    conto429 = 0
    for modello in MODELLI:
        for tentativo in range(3):
            try:
                r = requests.post(
                    f"https://generativelanguage.googleapis.com/v1beta/models/{modello}:generateContent",
                    headers={"x-goog-api-key": chiave, "Content-Type": "application/json"},
                    json={"contents": [{"role": "user", "parts": [{"text": prompt}]}],
                          "generationConfig": {"temperature": 0.3, "maxOutputTokens": 24000}},
                    timeout=300)
            except Exception as e:
                print(f"[{modello}] errore di rete: {type(e).__name__}")
                time.sleep(20)
                continue
            if r.status_code == 200:
                try:
                    parti = r.json()["candidates"][0]["content"]["parts"]
                    testo = "".join(p.get("text", "") for p in parti).strip()
                except Exception:
                    testo = ""
                if testo:
                    print(f"Briefing creato con {modello}")
                    return testo
                print(f"[{modello}] risposta vuota")
                continue
            print(f"[{modello}] errore {r.status_code}: {r.text[:300]}")
            if r.status_code == 429:
                conto429 += 1
                if conto429 >= 4:
                    sys.exit("Limite gratuito di Google raggiunto: riprova più tardi.")
                time.sleep(60)
                continue
            if r.status_code in (500, 503):
                time.sleep(30)
                continue
            break
    sys.exit("Nessun modello Gemini ha risposto.")


def elenco_archivio():
    voci = []
    for p in sorted(glob("docs/archivio/*.html"), reverse=True)[:14]:
        nome = os.path.basename(p)[:-5]
        try:
            d = datetime.strptime(nome, "%Y-%m-%d")
            etichetta = f"{GIORNI[d.weekday()]} {d.strftime('%d/%m/%Y')}"
        except ValueError:
            etichetta = nome
        voci.append(f'<li><a href="archivio/{nome}.html">{etichetta}</a></li>')
    return "<h2>Giorni precedenti</h2><ul>" + "".join(voci) + "</ul>" if voci else ""


def main():
    chiave = os.environ.get("GEMINI_API_KEY")
    if not chiave:
        sys.exit("Manca la chiave GEMINI_API_KEY.")
    news, n = leggi_news()
    if n == 0:
        sys.exit("Nessuna notizia trovata.")
    adesso = datetime.now(ROMA)
    data = f"{GIORNI[adesso.weekday()]} {adesso.strftime('%d/%m/%Y')}"
    prompt = PROMPT.replace("{DATA}", data).replace("{ORE}", str(ORE_INDIETRO)).replace("{NOTIZIE}", news)
    testo = chiedi_gemini(prompt, chiave)
    testo = testo.replace("<", "&lt;").replace(">", "&gt;")
    corpo = markdown.markdown(testo, extensions=["extra"])
    base = (PAGINA.replace("{{DATA}}", data).replace("{{ORA}}", adesso.strftime("%H:%M")).replace("{{CORPO}}", corpo))
    os.makedirs("docs/archivio", exist_ok=True)
    with open(f"docs/archivio/{adesso.strftime('%Y-%m-%d')}.html", "w", encoding="utf-8") as f:
        f.write(base.replace("{{ARCHIVIO}}", '<p><a href="../index.html">← Torna all\'ultimo briefing</a></p>'))
    with open("docs/index.html", "w", encoding="utf-8") as f:
        f.write(base.replace("{{ARCHIVIO}}", elenco_archivio()))
    print("Pagina salvata.")


main()
