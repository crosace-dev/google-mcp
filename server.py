"""Server MCP per ricerche web su Google tramite l'API Gemini.

Usa gli SDK ufficiali:

- ``mcp`` (Model Context Protocol Python SDK) per esporre il tool via MCP
- ``google-genai`` (Google Gen AI SDK) per la chiamata a Gemini con
  grounding tramite Google Search

Il tool ``google_search`` restituisce un risultato **strutturato** (modello
pydantic ``GoogleSearchResult``): il client MCP riceve sia il contenuto di
testo (JSON) sia ``structuredContent``, così da estrarre facilmente le fonti
citate (titolo e URL) e approfondirle con un tool di fetch pagine.

La chiave API va impostata nella variabile d'ambiente ``GEMINI_API_KEY``
(opzionalmente anche in un file ``.env`` nella root del progetto).

Avvio manuale (transport stdio):  python server.py
Ispezione con MCP Inspector:      mcp dev server.py
"""

from __future__ import annotations

import os
import time
from datetime import datetime, timezone
from email.utils import parsedate_to_datetime

from dotenv import load_dotenv
from google import genai
from google.genai import types
from mcp.server import MCPServer
from mcp.types import ToolAnnotations
from pydantic import BaseModel, Field

# Carica eventuale file .env nella root del progetto (non sovrascrive
# le variabili d'ambiente già impostate).
load_dotenv()

DEFAULT_MODEL = os.getenv("GEMINI_MODEL", "gemini-3.5-flash-lite")

# Attesa massima (in secondi) per cui si ritenta automaticamente dopo un 429
# quando Google indica un valore nel header Retry-After; attese più lunghe
# vengono soltanto riportate nel messaggio di errore.
MAX_AUTO_RETRY_WAIT = 20.0

_client: genai.Client | None = None


class Source(BaseModel):
    """Una fonte citata dalla ricerca Google."""

    title: str = Field(description="Titolo della pagina")
    url: str = Field(description="URL della pagina")


class GoogleSearchResult(BaseModel):
    """Risultato strutturato di una ricerca Google con grounding."""

    query: str = Field(description="La query su cui è stata fatta la ricerca")
    model: str = Field(description="Il modello Gemini usato per la ricerca")
    answer: str = Field(
        description="Risposta sintetizzata dal modello sulla base dei risultati"
    )
    sources: list[Source] = Field(
        default_factory=list,
        description="Fonti citate da Google (titolo e URL), deduplicate",
    )
    search_queries: list[str] = Field(
        default_factory=list,
        description="Query di ricerca effettivamente effettuate su Google",
    )


def get_client() -> genai.Client:
    """Restituisce (e memorizza in cache) il client Gemini.

    Raises:
        RuntimeError: se la variabile d'ambiente ``GEMINI_API_KEY`` non è impostata.
    """
    global _client
    if _client is None:
        api_key = os.getenv("GEMINI_API_KEY")
        if not api_key:
            raise RuntimeError(
                "GEMINI_API_KEY non impostata: configura la variabile "
                "d'ambiente oppure un file .env nella root del progetto."
            )
        _client = genai.Client(api_key=api_key)
    return _client


def _retry_after_seconds(exc: Exception) -> float | None:
    """Estrae il tempo di attesa (in secondi) dall'header ``Retry-After``.

    Quando applica il rate limiting, Google include questo header nella
    risposta 429; il valore può essere in secondi (``"5"``) oppure in
    formato HTTP-date (``"Wed, 21 Oct 2026 07:28:00 GMT"``).

    Returns:
        I secondi di attesa indicati da Google, oppure ``None`` se
        l'header non è presente o non è leggibile.
    """
    response = getattr(exc, "response", None)
    headers = getattr(response, "headers", None) if response is not None else None
    if not headers:
        return None
    value = headers.get("Retry-After")
    if not value:
        return None
    try:
        return max(0.0, float(value))
    except ValueError:
        pass
    try:
        target = parsedate_to_datetime(value)
        return max(0.0, (target - datetime.now(timezone.utc)).total_seconds())
    except (TypeError, ValueError):
        return None


def _call_gemini(query: str, model: str):
    """Chiama Gemini con il tool ``google_search`` (grounding) abilitato."""
    config = types.GenerateContentConfig(
        tools=[types.Tool(google_search=types.GoogleSearch())],
    )
    return get_client().models.generate_content(
        model=model,
        contents=query,
        config=config,
    )


def _extract_sources(response) -> tuple[list[Source], list[str]]:
    """Estrae fonti citate e query di ricerca dai metadata di grounding."""
    sources: list[Source] = []
    seen_urls: set[str] = set()
    search_queries: list[str] = []
    candidates = getattr(response, "candidates", None) or []
    if candidates:
        metadata = getattr(candidates[0], "grounding_metadata", None)
        if metadata is not None:
            for chunk in getattr(metadata, "grounding_chunks", None) or []:
                web = getattr(chunk, "web", None)
                if web is None:
                    continue
                uri = getattr(web, "uri", None)
                if not uri or uri in seen_urls:
                    continue
                seen_urls.add(uri)
                sources.append(
                    Source(title=getattr(web, "title", None) or uri, url=uri)
                )
            search_queries = list(getattr(metadata, "web_search_queries", None) or [])
    return sources, search_queries


mcp = MCPServer(
    "google-search",
    instructions=(
        "Server MCP per ricerche web su Google tramite l'API Gemini con "
        "grounding (Google Search). Il tool google_search esegue ricerche "
        "reali su Google e restituisce un risultato strutturato "
        "(GoogleSearchResult) con risposta sintetizzata, fonti citate "
        "(titolo e URL) e query effettuate. Workflow consigliato: usare "
        "google_search per le prime ricerche, poi approfondire gli URL in "
        "sources con un tool di lettura pagine."
    ),
)


@mcp.tool(
    annotations=ToolAnnotations(read_only_hint=True, open_world_hint=True),
)
def google_search(query: str, model: str = "") -> GoogleSearchResult:
    """Cerca su Google con Gemini (grounding con Google Search).

    Da usare per il primo giro di ricerche web: esegue ricerche reali su
    Google, sintetizza i risultati e restituisce una risposta strutturata
    con le fonti citate. Usa gli URL in ``sources`` per approfondire le
    pagine specifiche con un tool di fetch.

    Args:
        query: la domanda o i termini di ricerca.
        model: modello Gemini opzionale; se vuoto usa ``GEMINI_MODEL``
            oppure il default del server.

    Returns:
        ``GoogleSearchResult`` con ``answer`` (testo sintetizzato),
        ``sources`` (titolo e URL citati) e ``search_queries`` (query
        effettivamente effettuate su Google).

    Raises:
        RuntimeError: se la chiamata all'API Gemini fallisce (chiave non
            valida, quota esaurita, modello non disponibile, ecc.); il
            messaggio include indicazioni su come procedere.
    """
    model = model.strip() or DEFAULT_MODEL

    # L'SDK google-genai già ritenta internamente i 429 (5 tentativi con
    # backoff esponenziale 1s→60s). Qui onoriamo anche l'header Retry-After
    # di Google: se l'attesa indicata è breve, ritentiamo una volta; altrimenti
    # riportiamo il tempo di attesa nel messaggio di errore.
    for attempt in range(2):
        try:
            response = _call_gemini(query, model)
            break
        except Exception as exc:  # noqa: BLE001 - errorestre MCP: messaggio leggibile
            message = str(exc)
            if "RESOURCE_EXHAUSTED" not in message and "429" not in message:
                if "API key not valid" in message:
                    raise RuntimeError(
                        "Chiave API Google non valida: verifica GEMINI_API_KEY "
                        "oppure creane una nuova su "
                        f"https://aistudio.google.com/apikey. Dettaglio API: {message}"
                    ) from exc
                raise RuntimeError(f"Errore durante la ricerca Google: {message}") from exc
            wait = _retry_after_seconds(exc)
            if attempt == 0 and wait is not None and 0 < wait <= MAX_AUTO_RETRY_WAIT:
                time.sleep(wait)
                continue
            hint = ""
            if wait is not None:
                hint = (
                    f" Google indica di attendere circa {wait:.0f} secondi"
                    " prima della prossima chiamata."
                )
            raise RuntimeError(
                "Quota Gemini esaurita o non disponibile per questa chiave."
                + hint
                + " Controlla piano, fatturazione e rate limit su"
                " https://ai.dev/rate-limit oppure crea una nuova chiave in"
                " https://aistudio.google.com/apikey (un nuovo progetto Google"
                f" Cloud ha quota free tier rinnovata). Dettaglio API: {message}"
            ) from exc

    answer = (getattr(response, "text", None) or "").strip()
    if not answer:
        answer = "(il modello non ha restituito testo)"
    sources, search_queries = _extract_sources(response)

    return GoogleSearchResult(
        query=query,
        model=model,
        answer=answer,
        sources=sources,
        search_queries=search_queries,
    )


def main() -> None:
    """Avvia il server MCP su stdio.

    Entry point sia per l'esecuzione diretta (``python server.py``) sia
    per lo script console ``google-mcp`` esposto dal pacchetto (usato ad
    esempio da ``uvx``).
    """
    mcp.run(transport="stdio")


if __name__ == "__main__":
    main()
