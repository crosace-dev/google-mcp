# google-mcp

Server [MCP](https://modelcontextprotocol.io) per effettuare **ricerche web su Google** tramite l'API Gemini, con *grounding* (Google Search) e citazioni delle fonti.

Costruito con gli SDK ufficiali:

- [mcp](https://github.com/modelcontextprotocol/python-sdk) — Model Context Protocol Python SDK (v2)
- [google-genai](https://github.com/googleapis/python-genai) — Google Gen AI SDK

## Tool esposti

### `google_search`

Cerca su Google con Gemini abilitando il tool `google_search` (grounding).

| Parametro | Tipo | Descrizione |
|---|---|---|
| `query` | string | domanda o termini di ricerca (obbligatorio) |
| `model` | string | modello Gemini opzionale (default: `GEMINI_MODEL` o `gemini-3.5-flash-lite`) |

Restituisce un risultato **strutturato** (modello pydantic `GoogleSearchResult`, esposto anche come `structuredContent` MCP):

- `answer`: la risposta sintetizzata del modello;
- `sources`: le **fonti citate** (`title` e `url`), deduplicate — da usare per approfondire con un tool di fetch pagine;
- `search_queries`: le query di ricerca effettivamente effettuate da Google;
- `query` e `model`: eco della richiesta.

Gestione errori: sui 429 il server legge l'header `Retry-After` di Google (retry automatico se l'attesa è ≤ 20s, altrimenti il messaggio di errore riporta quanto attendere); sulla chiave non valida (403) suggerisce di verificarla o rigenerarla.

## Setup

```bash
# dalla root del progetto (Python >= 3.11)
python -m venv .venv
.venv/Scripts/pip install -e .        # oppure: pip install "mcp[cli]" google-genai python-dotenv

# configura la chiave API
cp .env.example .env                  # poi inserisci GEMINI_API_KEY
# oppure esporta la variabile d'ambiente GEMINI_API_KEY
```

La chiave si ottiene su [Google AI Studio](https://aistudio.google.com/apikey).

## Avvio e test

```bash
.venv/Scripts/python server.py        # avvio stdio (per client MCP)
.venv/Scripts/mcp dev server.py       # ispezione interattiva con MCP Inspector
```

## Registrazione in Pi

In [`.pi/mcp.json.example`](.pi/mcp.json.example) trovi un esempio di configurazione. Copialo in `.pi/mcp.json` (config **di progetto**, letta solo dopo il *project trust*) oppure usane i contenuti per registrare il server **a livello utente** in `~/.pi/agent/mcp.json`. In alternativa, da shell:

```bash
pi mcp add -l google-search --env GEMINI_API_KEY='${GEMINI_API_KEY}' -- \
  <percorso-progetto>/.venv/Scripts/python.exe <percorso-progetto>/server.py
```

> Sostituisci `<percorso-progetto>` con il path locale del progetto (o del clone da GitHub). Su Windows l'eseguibile del venv è `.venv/Scripts/python.exe`, su Linux/macOS `.venv/bin/python`.

Il tool sarà disponibile come `mcp__google_search__google_search`. In una sessione Pi usa `/mcp` per verificare la connessione.

## Workflow consigliato con DuckDuckGo

1. **Prime ricerche** con `google_search`: ottieni risposta + riferimenti (URL delle fonti).
2. **Approfondimento** con il tool DuckDuckGo (`fetch_content`) sugli URL più rilevanti trovati al punto 1.
3. Se una query DuckDuckGo non basta, ripeti il ciclo con query più mirate ricavate dai risultati.

## Pubblicazione su GitHub

```bash
git init
git add .
git commit -m "Server MCP per ricerche Google via Gemini (grounding)"
git branch -M main
git remote add origin https://github.com/crosace-dev/google-mcp.git
git push -u origin main
```

> Nota: `.env` è già in `.gitignore`; la chiave API passa solo dalla variabile d'ambiente.
