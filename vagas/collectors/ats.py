"""Páginas de vagas dos próprios estúdios e publishers de games.

Greenhouse, Lever, Ashby e Teamtailor publicam as vagas dos clientes em APIs/feeds
públicos feitos para outros sites mostrarem (não precisam de login nem de chave).
A lista de estúdios fica em config/site.json; cada um é consultado uma vez por coleta.
Um estúdio fora do ar não derruba os outros.
"""
from __future__ import annotations

import html
import logging
import re
import xml.etree.ElementTree as ET

from .. import http
from ..util import html_to_text, to_iso
from .boards import _item

log = logging.getLogger("vagas")


def _cada_quadro(source: dict, buscar) -> list[dict]:
    """Roda `buscar(quadro)` para cada estúdio da lista; erro em um não para os outros."""
    out, erros = [], []
    for quadro in source["params"]["quadros"]:
        try:
            out += buscar(quadro)
        except http.RateLimited:
            raise  # a plataforma pediu para esperar: para tudo e tenta na próxima coleta
        except http.CollectError as e:
            erros.append(f"{quadro}: {e}")
            log.warning("%s/%s: %s", source["id"], quadro, e)
    if erros and not out:
        raise http.CollectError("; ".join(erros)[:300])
    return out


# ---------------------------------------------------------------- Greenhouse
# O Greenhouse não tem campo "remoto": só conta como remota se o LOCAL ou o TÍTULO disser.
# (A descrição costuma citar "remote" à toa, e aí uma vaga presencial em São Paulo entraria.)
_REMOTO = re.compile(r"\bremot[eao]\b|\banywhere\b|\bwork from home\b|\bhome[- ]?office\b", re.I)


def greenhouse(source: dict) -> list[dict]:
    def buscar(quadro):
        data = http.get_json(f"https://boards-api.greenhouse.io/v1/boards/{quadro}/jobs", params={"content": "true"})
        empresa = data.get("meta", {}).get("company_name") if isinstance(data.get("meta"), dict) else None
        itens = []
        for j in data.get("jobs") or []:
            local = ((j.get("location") or {}).get("name") or "").strip()
            remota = bool(_REMOTO.search(local) or _REMOTO.search(j.get("title") or ""))
            itens.append(_item(
                source_item_id=f"{quadro}:{j.get('id')}",
                title=j.get("title"),
                company=j.get("company_name") or empresa or source["params"].get("nomes", {}).get(quadro),
                description=html_to_text(html.unescape(j.get("content") or "")),
                source_url=j.get("absolute_url"), apply_url=j.get("absolute_url"),
                published_at=to_iso(j.get("first_published") or j.get("updated_at")),
                community=f"Greenhouse · {quadro}",
                location_text=local or None,
                tags=[d.get("name") for d in j.get("departments") or [] if isinstance(d, dict)],
                raw={"workplace_type": "remote" if remota else "onsite"},
            ))
        return itens
    return _cada_quadro(source, buscar)


# ---------------------------------------------------------------- Lever
_LEVER_MODO = {"remote": "remote", "hybrid": "hybrid", "on-site": "onsite", "onsite": "onsite"}


def lever(source: dict) -> list[dict]:
    def buscar(quadro):
        itens = []
        for j in http.get_json(f"https://api.lever.co/v0/postings/{quadro}", params={"mode": "json"}) or []:
            cat = j.get("categories") or {}
            locais = cat.get("allLocations") or ([cat["location"]] if cat.get("location") else [])
            modo = _LEVER_MODO.get((j.get("workplaceType") or "").lower())
            itens.append(_item(
                source_item_id=f"{quadro}:{j.get('id')}",
                title=j.get("text"),
                company=source["params"].get("nomes", {}).get(quadro, quadro.title()),
                description="\n\n".join(x for x in (j.get("descriptionPlain"), j.get("additionalPlain")) if x),
                source_url=j.get("hostedUrl"), apply_url=j.get("applyUrl") or j.get("hostedUrl"),
                published_at=to_iso(j.get("createdAt")),
                community=f"Lever · {quadro}",
                location_text=", ".join(locais) or None,
                tags=[x for x in (cat.get("team"), cat.get("department"), cat.get("commitment")) if x],
                raw={"workplace_type": modo} if modo else {},
            ))
        return itens
    return _cada_quadro(source, buscar)


# ---------------------------------------------------------------- Ashby
_ASHBY_MODO = {"remote": "remote", "hybrid": "hybrid", "onsite": "onsite"}


def ashby(source: dict) -> list[dict]:
    def buscar(quadro):
        data = http.get_json(f"https://api.ashbyhq.com/posting-api/job-board/{quadro}", params={"includeCompensation": "true"})
        itens = []
        for j in data.get("jobs") or []:
            if j.get("isListed") is False:
                continue
            locais = [j.get("location")] + [x.get("location") for x in j.get("secondaryLocations") or [] if isinstance(x, dict)]
            modo = _ASHBY_MODO.get((j.get("workplaceType") or "").lower()) or ("remote" if j.get("isRemote") else None)
            itens.append(_item(
                source_item_id=f"{quadro}:{j.get('id')}",
                title=j.get("title"),
                company=source["params"].get("nomes", {}).get(quadro, quadro.title()),
                description=j.get("descriptionPlain") or html_to_text(j.get("descriptionHtml")),
                source_url=j.get("jobUrl"), apply_url=j.get("applyUrl") or j.get("jobUrl"),
                published_at=to_iso(j.get("publishedAt")),
                community=f"Ashby · {quadro}",
                location_text=", ".join(x for x in locais if x) or None,
                tags=[x for x in (j.get("department"), j.get("team")) if x],
                raw={"workplace_type": modo} if modo else {},
            ))
        return itens
    return _cada_quadro(source, buscar)


# ---------------------------------------------------------------- Teamtailor (RSS da página de vagas)
_TT = "{https://teamtailor.com/locations}"
_TT_MODO = {"fully": "remote", "hybrid": "hybrid", "temporary": "hybrid", "onsite": "onsite", "none": "onsite"}


def teamtailor(source: dict) -> list[dict]:
    def buscar(quadro):
        url = quadro if quadro.startswith("http") else f"https://{quadro}.teamtailor.com/jobs.rss"
        texto = http.get_text(url)
        try:
            root = ET.fromstring(texto)
        except ET.ParseError as e:
            raise http.CollectError(f"RSS inválido: {e}") from e
        ns = dict(re.findall(r'xmlns:(\w+)="([^"]+)"', texto[:2000]))
        tt = "{" + ns.get("tt", "https://teamtailor.com/locations") + "}"
        empresa = (root.findtext("channel/title") or "").strip() or None
        itens = []
        for it in root.iter("item"):
            locais = []
            for loc in it.iter(f"{tt}location"):
                nome = (loc.findtext(f"{tt}name") or "").strip()
                if nome.lower() == "remote":
                    locais.append("Remote")  # o endereço junto é só a sede do estúdio
                    continue
                partes = [nome] + [(loc.findtext(f"{tt}{k}") or "").strip() for k in ("city", "country")]
                locais.append(", ".join(dict.fromkeys(x for x in partes if x)))
            locais = list(dict.fromkeys(x for x in locais if x))
            if len(locais) > 1 and "Remote" in locais:
                locais.remove("Remote")  # "Remote" + lugares: valem os lugares
            modo = _TT_MODO.get((it.findtext("remoteStatus") or "").strip().lower())
            link = (it.findtext("link") or "").strip()
            itens.append(_item(
                source_item_id=f"{quadro}:{(it.findtext('guid') or link).strip()}",
                title=(it.findtext("title") or "").strip(),
                company=source["params"].get("nomes", {}).get(quadro) or empresa,
                description=html_to_text(it.findtext("description")),
                source_url=link, apply_url=link,
                published_at=to_iso(it.findtext("pubDate")),
                community=f"Teamtailor · {quadro}",
                location_text="; ".join(locais) or None,
                tags=[x for x in ((it.findtext(f"{tt}department") or "").strip(), (it.findtext(f"{tt}role") or "").strip()) if x],
                raw={"workplace_type": modo} if modo else {},
            ))
        return itens
    return _cada_quadro(source, buscar)
