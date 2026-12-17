#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Baixa provas/gabaritos do Estude Grátis para uso pessoal.

Regras obedecidas:
- robots.txt consultado antes de cada URL;
- no minimo 2 segundos entre requisicoes;
- limite por banca obrigatorio na coleta;
- parada imediata em 403/429/captcha (sem contornos);
- nenhum acesso a login/cadastro/area de conta.
"""

from __future__ import annotations

import argparse
import csv
import logging
import re
import sys
import time
import unicodedata
from collections import Counter, defaultdict
from dataclasses import dataclass
from pathlib import Path
from urllib.parse import quote, unquote_plus, urljoin, urlparse

import requests
from bs4 import BeautifulSoup

BASE = "https://www.estudegratis.com.br"
DELAY_PADRAO = 2.2
TIMEOUT = (15, 60)
UA = "EstudeGratisEstudoPessoal/1.0 (download de provas para estudo pessoal)"

PALAVRAS_BLOQUEIO = (
    "just a moment",
    "attention required",
    "verifique se você é",
    "verifique se voce e",
    "você é um robô",
    "voce e um robo",
    "acesso negado",
    "acesso bloqueado",
    "desafio de segurança",
    "desafio de seguranca",
    "security check",
    "digite o captcha",
    "captcha",
    "recaptcha",
    "cloudflare",
)

# No corpo da pagina so estes indicam bloqueio real; "captcha"/"recaptcha"
# podem aparecer em scripts normais de paginas sem resultados.
MARCADORES_BLOQUEIO_CORPO = (
    "just a moment",
    "attention required",
    "verifique se você é",
    "verifique se voce e",
    "você é um robô",
    "voce e um robo",
    "acesso negado",
    "acesso bloqueado",
    "desafio de segurança",
    "desafio de seguranca",
    "security check",
)

UFS = {
    "AC", "AL", "AP", "AM", "BA", "CE", "DF", "ES", "GO", "MA", "MT", "MS",
    "MG", "PA", "PB", "PR", "PE", "PI", "RJ", "RN", "RS", "RO", "RR", "SC",
    "SP", "SE", "TO",
}

SEEDS_BANCAS = (
    "CESPE",
    "CEBRASPE",
    "FCC",
    "FGV",
    "VUNESP",
    "CESGRANRIO",
    "QUADRIX",
    "FUNDATEC",
    "COMPERVE",
    "CETREDE",
    "IDECAN",
    "IBADE",
    "FAPEAM",
    "FAPES",
    "FUNDEP",
    "COPEVE",
    "UPF",
    "UEPG",
    "UNIOESTE",
    "UFPR",
    "UFMG",
    "UFRJ",
    "UNB",
    "INÉDITA",
    "ALESPE",
    "FATEC",
    "CESGRANRIO",
    "INSTITUTO AOCP",
    "CONSULTORIA EM RECURSOS HUMANOS",
)

log = logging.getLogger("baixar_provas")


class BloqueioSite(Exception):
    """Sinaliza 403/429/captcha: encerrar tudo sem tentar contornar."""


class Requisitador:
    """Sessao unica com robots.txt, delay global e politica de retry."""

    def __init__(self, delay: float = DELAY_PADRAO, retries: int = 3):
        self.delay = max(2.0, float(delay))
        self.retries = retries
        self._ultimo = 0.0
        self.s = requests.Session()
        self.s.headers.update(
            {
                "User-Agent": UA,
                "Accept": "text/html,application/xhtml+xml,application/pdf;q=0.9,*/*;q=0.8",
                "Accept-Language": "pt-BR,pt;q=0.9",
            }
        )
        self.rp = None
        self._carregar_robots()

    def _esperar(self) -> None:
        if self._ultimo:
            decorrido = time.monotonic() - self._ultimo
            if decorrido < self.delay:
                time.sleep(self.delay - decorrido)
        self._ultimo = time.monotonic()

    def _carregar_robots(self) -> None:
        self._esperar()
        r = self.s.get(urljoin(BASE, "/robots.txt"), timeout=TIMEOUT)
        if r.status_code != 200:
            raise BloqueioSite(f"robots.txt indisponivel (HTTP {r.status_code})")
        from urllib.robotparser import RobotFileParser

        self.rp = RobotFileParser()
        self.rp.parse(r.text.splitlines())
        log.info("robots.txt carregado; User-Agent=%s", UA)

    def _permitido(self, url: str) -> bool:
        caminho = urlparse(url).path
        permitidos = ("/provas", "/images/provas/", "/robots.txt")
        if not any(caminho.startswith(p) for p in permitidos):
            raise BloqueioSite(f"URL fora da allowlist: {url}")
        if not self.rp.can_fetch(UA, url):
            raise BloqueioSite(f"robots.txt nao permite: {url}")
        return True

    def get(self, url: str, *, stream: bool = False) -> requests.Response:
        self._permitido(url)
        ultimo_erro = None
        for tentativa in range(1, self.retries + 1):
            self._esperar()
            try:
                r = self.s.get(url, timeout=TIMEOUT, stream=stream, allow_redirects=True)
            except requests.RequestException as exc:
                ultimo_erro = exc
                log.warning("Erro de rede (%s/%s) em %s: %s", tentativa, self.retries, url, exc)
                continue
            if r.status_code in (401, 403, 429):
                r.close()
                raise BloqueioSite(f"HTTP {r.status_code} em {url} -- ABORTANDO")
            if r.status_code >= 500:
                ultimo_erro = RuntimeError(f"HTTP {r.status_code}")
                log.warning("HTTP %s (%s/%s) em %s", r.status_code, tentativa, self.retries, url)
                r.close()
                continue
            return r
        raise RuntimeError(f"Falhou apos {self.retries} tentativas: {url} ({ultimo_erro})")


def verificar_bloqueio(html: str, url: str, marcador_normal: str) -> None:
    """So acusa captcha quando o conteudo esperado nao esta presente."""
    if not html:
        return
    try:
        s = BeautifulSoup(html, "html.parser")
        titulo = s.title.get_text(" ", strip=True) if s.title else ""
    except Exception:
        titulo = ""
    if any(p in titulo.lower() for p in PALAVRAS_BLOQUEIO):
        raise BloqueioSite(f"Captcha/pagina de bloqueio no titulo: {titulo!r} ({url})")
    if marcador_normal and marcador_normal.lower() in html[:20000].lower():
        return
    trecho = html[:5000].lower()
    if any(p in trecho for p in MARCADORES_BLOQUEIO_CORPO):
        raise BloqueioSite(f"Possivel captcha/bloqueio em {url}")


def normalizar(texto: str) -> str:
    sem_acento = unicodedata.normalize("NFKD", texto or "")
    sem_acento = "".join(c for c in sem_acento if not unicodedata.combining(c))
    return re.sub(r"[^a-z0-9]+", " ", sem_acento.lower()).strip()


def slugify(texto: str) -> str:
    return re.sub(r"-+", "-", normalizar(texto).replace(" ", "-")).strip("-")


def url_listagem(pagina: int = 1, tag: str | None = None) -> str:
    url = f"{BASE}/provas" if pagina <= 1 else f"{BASE}/provas/pagina/{pagina}"
    if tag:
        url += "?tag=" + quote(tag, safe="")
    return url


@dataclass
class Card:
    slug: str
    titulo: str
    ano: str
    descricao: str
    tags: list[str]
    url: str
    badges: set[str]


def parse_listagem(html: str) -> tuple[int | None, int, list[Card]]:
    s = BeautifulSoup(html, "html.parser")
    total = None
    el = s.select_one(".search-bar-count")
    if el:
        m = re.search(r"de\s+([\d\.]+)", el.get_text(" ", strip=True))
        if m:
            total = int(m.group(1).replace(".", ""))

    ultima = 1
    for a in s.select("a[href*='/provas/pagina/']"):
        m = re.search(r"/provas/pagina/(\d+)", a.get("href", ""))
        if m:
            ultima = max(ultima, int(m.group(1)))

    cards: list[Card] = []
    for a in s.select("a.prova-card"):
        href = a.get("href", "")
        slug = urlparse(href).path.rstrip("/").split("/")[-1]
        if not slug:
            continue
        titulo = a.select_one(".prova-titulo")
        descricao = a.select_one(".prova-descricao")
        ano = a.select_one(".prova-ano")
        badges: set[str] = set()
        for b in a.select(".prova-badge"):
            classes = b.get("class", [])
            if "prova-badge-arquivo" in classes:
                badges.add("prova")
            elif "prova-badge-gabarito" in classes:
                badges.add("gabarito")
            elif "prova-badge-edital" in classes:
                badges.add("edital")
        cards.append(
            Card(
                slug=slug,
                titulo=titulo.get_text(" ", strip=True) if titulo else "",
                ano=ano.get_text(strip=True) if ano else "",
                descricao=descricao.get_text(" ", strip=True) if descricao else "",
                tags=[t.get_text(" ", strip=True) for t in a.select(".prova-tag")],
                url=href,
                badges=badges,
            )
        )
    return total, ultima, cards


def extrair_banca(descricao: str) -> str | None:
    m = re.search(r"organizad[ao]\s+pel[ao]\s+(.+)$", descricao, flags=re.I)
    if not m:
        return None
    cand = m.group(1)
    cand = re.sub(r"\s*\.\.\.\s*$", "", cand)
    cand = re.split(r"\s+para\s+", cand, maxsplit=1)[0]
    cand = re.sub(r"\s+(para|por|p)$", "", cand, flags=re.I)
    cand = re.sub(r"\s+[a-z]$", "", cand, flags=re.I)
    cand = cand.strip(" .,-")
    if len(cand) < 2 or len(cand) > 80 or len(cand.split()) > 7:
        return None
    if cand.upper() in UFS or normalizar(cand) in {"para", "por", "p"}:
        return None
    return cand


def escolher_nome(candidato: str, tags: list[str]) -> str:
    """Prefere a tag curta (ex.: 'Quadrix') a um nome longo da descricao."""
    chave = normalizar(candidato)
    opcoes = [t for t in tags if len(normalizar(t)) >= 2 and normalizar(t) in chave]
    if opcoes:
        return max(opcoes, key=lambda t: len(normalizar(t)))
    return candidato


def descobrir_bancas(args, req: Requisitador) -> int:
    log.info("=== DESCOBERTA DE BANCAS ===")
    url = url_listagem(1)
    r = req.get(url)
    verificar_bloqueio(r.text, url, "provas-grid")
    total, ultima, cards = parse_listagem(r.text)
    log.info("Pagina 1: total=%s cards=%s ultima=%s", total, len(cards), ultima)

    limite = args.max_paginas or ultima
    limite = min(limite, ultima)
    tag_counter: Counter[str] = Counter()
    candidatos: Counter[str] = Counter()
    nomes_por_chave: dict[str, Counter[str]] = defaultdict(Counter)

    def consumir(lista_cards: list[Card]) -> None:
        for c in lista_cards:
            for t in c.tags:
                tag_counter[t] += 1
            banca = extrair_banca(c.descricao)
            if banca:
                nome = escolher_nome(banca, c.tags)
                candidatos[nome] += 1
                nomes_por_chave[normalizar(nome)][nome] += 1

    consumir(cards)
    for pagina in range(2, limite + 1):
        url = url_listagem(pagina)
        r = req.get(url)
        verificar_bloqueio(r.text, url, "provas-grid")
        _, _, pagina_cards = parse_listagem(r.text)
        consumir(pagina_cards)
        if pagina % 50 == 0 or pagina == limite:
            log.info("Pagina %s/%s | candidatos=%s | tags=%s", pagina, limite, len(candidatos), len(tag_counter))

    for seed in SEEDS_BANCAS:
        if normalizar(seed) not in nomes_por_chave:
            candidatos[seed] += 0
            nomes_por_chave[normalizar(seed)][seed] += 1

    log.info("Scan concluido: %s paginas, %s candidatos, %s tags distintas", limite, len(candidatos), len(tag_counter))

    # Ordena: quantidade de ocorrencias na descricao, depois nome.
    ordenados = sorted(candidatos.items(), key=lambda kv: (-kv[1], kv[0].lower()))
    candidatos_verificar = ordenados[: args.verificar_top]
    if args.verificar_top:
        for seed in SEEDS_BANCAS:
            if all(normalizar(seed) != normalizar(n) for n, _ in candidatos_verificar):
                candidatos_verificar.append((seed, 0))

    linhas = []
    Falhas = []
    for nome, ocorrencias in candidatos_verificar:
        chave = normalizar(nome)
        tag_text = None
        for t, _cnt in tag_counter.most_common():
            if normalizar(t) == chave:
                tag_text = t
                break
        slug_inicial = slugify(tag_text or nome)
        resultado = verificar_tag(req, nome, slug_inicial)
        if resultado:
            linhas.append((resultado["banca"], resultado["tag"], resultado["provas"], resultado["url"]))
            log.info("BANCA OK: %-38s tag=%-28s provas=%s", resultado["banca"], resultado["tag"], resultado["provas"])
        else:
            Falhas.append((nome, slug_inicial))
            log.warning("BANCA SEM TAG VALIDA: %s (slug=%s)", nome, slug_inicial)

    linhas.sort(key=lambda r: -r[2])
    arquivo = Path(args.bancas_saida)
    with arquivo.open("w", newline="", encoding="utf-8-sig") as f:
        w = csv.writer(f)
        w.writerow(["banca", "tag", "provas", "url"])
        w.writerows(linhas)

    detalhado = arquivo.with_name("bancas_candidatas.csv")
    with detalhado.open("w", newline="", encoding="utf-8-sig") as f:
        w = csv.writer(f)
        w.writerow(["banca", "ocorrencias_descricao", "slug_testado", "verificado"])
        verificadas = {normalizar(n) for n, _t, _p, _u in linhas}
        for nome, ocorrencias in ordenados:
            w.writerow([nome, ocorrencias, slugify(nome), "sim" if normalizar(nome) in verificadas else "nao"])

    print("\n===== RESUMO DA DESCOBERTA =====")
    print(f"Bancas encontradas (verificadas): {len(linhas)}")
    print(f"Candidatos coletados: {len(candidatos)} | sem tag valida: {len(Falhas)}")
    print(f"Arquivo: {arquivo}")
    print("\n--- 40 MAIORES BANCAS ---")
    print(f"{'#':>3}  {'BANCA':<38} {'TAG':<26} {'PROVAS':>8}")
    for i, (banca, tag, provas, _url) in enumerate(linhas[:40], 1):
        print(f"{i:>3}  {banca[:38]:<38} {tag[:26]:<26} {provas:>8}")
    return 0


def verificar_tag(req: Requisitador, nome: str, slug: str) -> dict | None:
    chave = normalizar(nome)
    tentados: set[str] = set()
    slug_atual = slug
    for _ in range(3):
        if slug_atual in tentados:
            break
        tentados.add(slug_atual)
        url = url_listagem(1, slug_atual)
        r = req.get(url)
        verificar_bloqueio(r.text, url, "provas-grid")
        total, _ultima, cards = parse_listagem(r.text)
        if not total or not cards:
            return None
        ok = False
        for c in cards:
            if chave and (chave in normalizar(c.descricao) or any(normalizar(t) == chave for t in c.tags)):
                ok = True
                break
        if ok:
            return {"banca": nome, "tag": slug_atual, "provas": total, "url": url}

        # Fallback: busca o link de categoria na pagina de detalhe do primeiro card.
        detalhe = req.get(cards[0].url)
        verificar_bloqueio(detalhe.text, cards[0].url, "sobre a prova")
        s = BeautifulSoup(detalhe.text, "html.parser")
        for a in s.select("a[href*='tag=']"):
            m = re.search(r"[?&]tag=([^&]+)", a.get("href", ""))
            if not m:
                continue
            candidato = unquote_plus(m.group(1))
            nc = normalizar(candidato)
            parecido = nc == chave or (
                len(chave) >= 3 and (nc.startswith(chave) or chave.startswith(nc))
            )
            if parecido and candidato not in tentados:
                slug_atual = candidato
                break
        else:
            return None
    return None


def ler_bancas(caminho: Path) -> list[dict]:
    with caminho.open("r", newline="", encoding="utf-8-sig") as f:
        return [r for r in csv.DictReader(f) if r.get("tag")]


def validar_tags(args, req: Requisitador) -> int:
    linhas = ler_bancas(Path(args.tags_arquivo))
    if not linhas:
        print("bancas.csv vazio")
        return 1
    amostra = linhas[:5]
    print("\n===== VALIDACAO DE TAGS (5 bancas) =====")
    invalidas = []
    for row in amostra:
        tag = row["tag"]
        url = url_listagem(1, tag)
        r = req.get(url)
        verificar_bloqueio(r.text, url, "provas-grid")
        total, ultima, cards = parse_listagem(r.text)
        titulos = [c.titulo for c in cards[:2]]
        status = "OK" if total and cards else "FALHOU"
        print(f"[{status}] {row['banca']} | tag={tag} | provas={total} | paginas={ultima}")
        for t in titulos:
            print(f"         ex.: {t}")
        if not total or not cards:
            invalidas.append(row)
    if invalidas:
        print("\nTags invalidas:", ", ".join(r["tag"] for r in invalidas))
        return 2
    return 0


def carregar_manifest(caminho: Path) -> dict[tuple[str, str, str], dict]:
    if not caminho.exists():
        return {}
    with caminho.open("r", newline="", encoding="utf-8-sig") as f:
        return {
            (r.get("tag", ""), r.get("slug", ""), r.get("tipo", "")): r
            for r in csv.DictReader(f)
        }


def nome_arquivo(tipo: str, slug: str) -> list[str]:
    # O slug do card ja comeca com "prova-"; os PDFs usam esse slug como base.
    base = slug if slug.startswith("prova-") else f"prova-{slug}"
    if tipo == "prova":
        return [f"{base}.pdf", f"prova-{slug}.pdf"]
    if tipo == "gabarito":
        return [f"gabarito-{base}.pdf", f"gabarito-{slug}.pdf"]
    if tipo == "edital":
        return [f"edital-{base}.pdf", f"edital-{slug}.pdf"]
    return []


def links_detalhe(html: str) -> dict[str, list[str]]:
    s = BeautifulSoup(html, "html.parser")
    resultado: dict[str, list[str]] = {"prova": [], "gabarito": [], "edital": []}
    for a in s.select("a[href]"):
        href = a.get("href", "")
        if "/images/provas/" not in href or not href.lower().endswith(".pdf"):
            continue
        nome = href.rsplit("/", 1)[-1]
        if nome.startswith("gabarito-"):
            resultado["gabarito"].append(href)
        elif nome.startswith("edital-"):
            resultado["edital"].append(href)
        elif nome.startswith("prova-"):
            resultado["prova"].append(href)
    return resultado


def baixar_pdf(req: Requisitador, url: str, destino: Path) -> tuple[bool, str, int]:
    tmp = destino.with_name(destino.name + ".part")
    try:
        r = req.get(url, stream=True)
        try:
            if r.status_code != 200:
                return False, f"HTTP {r.status_code}", 0
            tamanho = 0
            with tmp.open("wb") as f:
                for chunk in r.iter_content(65536):
                    if chunk:
                        f.write(chunk)
                        tamanho += len(chunk)
        finally:
            r.close()
        with tmp.open("rb") as f:
            cabecalho = f.read(5)
        if cabecalho != b"%PDF-":
            tmp.unlink(missing_ok=True)
            return False, "nao e PDF (assinatura invalida)", tamanho
        tmp.replace(destino)
        return True, "ok", tamanho
    except BloqueioSite:
        tmp.unlink(missing_ok=True)
        raise
    except Exception as exc:
        tmp.unlink(missing_ok=True)
        return False, f"erro: {exc}", 0


def processar_prova(
    card: Card,
    banca: str,
    tag: str,
    args,
    req: Requisitador,
    manifest: dict,
    manifest_path: Path,
    escritor,
) -> None:
    for tipo in args.so:
        chave = (tag, card.slug, tipo)
        anterior = manifest.get(chave)
        destino = Path(args.saida) / tag / f"{card.slug}-{tipo}.pdf"
        if anterior and anterior.get("status") == "ok" and destino.exists() and destino.stat().st_size > 0:
            continue

        destino.parent.mkdir(parents=True, exist_ok=True)
        urls: list[str] = []
        if args.modo_links in ("auto", "direto"):
            urls = [f"{BASE}/images/provas/{n}" for n in nome_arquivo(tipo, card.slug)]

        sucesso = False
        url_usado = None
        motivo = "sem URL candidata"
        tamanho = 0
        for url in urls:
            ok, motivo, tamanho = baixar_pdf(req, url, destino)
            if ok:
                sucesso = True
                url_usado = url
                break

        if not sucesso and args.modo_links == "auto":
            detalhe = req.get(card.url)
            verificar_bloqueio(detalhe.text, card.url, "sobre a prova")
            encontrados = links_detalhe(detalhe.text).get(tipo, [])
            for href in encontrados:
                url = urljoin(BASE, href)
                ok, motivo, tamanho = baixar_pdf(req, url, destino)
                if ok:
                    sucesso = True
                    url_usado = url
                    break

        escritor.writerow(
            [
                banca,
                tag,
                card.slug,
                card.titulo,
                card.ano,
                tipo,
                url_usado or (urls[0] if urls else card.url),
                str(destino),
                tamanho,
                "ok" if sucesso else "falha",
                "" if sucesso else motivo,
            ]
        )
        # O flush do arquivo e feito pelo chamador apos cada prova.
        manifest[chave] = {"status": "ok" if sucesso else "falha"}
        if sucesso:
            log.info("OK   %-10s %-8s %-58s %8s bytes", tag[:10], tipo, card.slug[:58], tamanho)
        else:
            log.warning("FALHA %-10s %-8s %-58s %s", tag[:10], tipo, card.slug[:58], motivo)


def coletar(args, req: Requisitador) -> int:
    if args.tags_arquivo:
        bancas = ler_bancas(Path(args.tags_arquivo))
    else:
        bancas = [{"banca": t, "tag": t, "provas": ""} for t in args.tag]

    if args.offset_bancas:
        bancas = bancas[args.offset_bancas :]
    if args.limite_bancas:
        bancas = bancas[: args.limite_bancas]

    saida = Path(args.saida)
    saida.mkdir(parents=True, exist_ok=True)
    manifest_path = saida / "manifest.csv"
    manifest = carregar_manifest(manifest_path)
    novo_arquivo = not manifest_path.exists()
    with manifest_path.open("a", newline="", encoding="utf-8-sig") as f:
        escritor = csv.writer(f)
        if novo_arquivo:
            escritor.writerow(
                ["banca", "tag", "slug", "titulo", "ano", "tipo", "url", "arquivo", "bytes", "status", "motivo"]
            )
            f.flush()

        total_provas = 0
        for row in bancas:
            tag = row["tag"]
            banca = row.get("banca") or tag
            log.info("=== BANCA %s (tag=%s, acervo=%s) ===", banca, tag, row.get("provas", ""))
            pagina = 1
            coletadas = 0
            while coletadas < args.max_por_tag:
                url = url_listagem(pagina, tag)
                r = req.get(url)
                verificar_bloqueio(r.text, url, "provas-grid")
                total, ultima, cards = parse_listagem(r.text)
                if not cards:
                    log.warning("Sem cards em %s", url)
                    break
                for card in cards:
                    if coletadas >= args.max_por_tag:
                        break
                    processar_prova(card, banca, tag, args, req, manifest, manifest_path, escritor)
                    f.flush()
                    coletadas += 1
                    total_provas += 1
                pagina += 1
                if pagina > ultima:
                    break
            log.info("Banca %s concluida: %s provas processadas", banca, coletadas)

    print("\n===== RESUMO DA COLETA =====")
    print(f"Bancas processadas: {len(bancas)}")
    print(f"Provas processadas: {total_provas}")
    final = carregar_manifest(manifest_path)
    ok = sum(1 for v in final.values() if v.get("status") == "ok")
    falhas = sum(1 for v in final.values() if v.get("status") == "falha")
    print(f"PDFs ok: {ok} | falhas registradas: {falhas}")
    print(f"Manifest: {manifest_path}")
    return 0


def resumir(args) -> int:
    saida = Path(args.saida)
    manifest = saida / "manifest.csv"
    if not manifest.exists():
        print(f"Manifest nao encontrado: {manifest}")
        return 1
    with manifest.open("r", newline="", encoding="utf-8-sig") as f:
        linhas = list(csv.DictReader(f))
    ok = [r for r in linhas if r.get("status") == "ok"]
    falhas = [r for r in linhas if r.get("status") != "ok"]
    provas = {(r.get("tag", ""), r.get("slug", "")) for r in ok}
    por_banca: dict[str, set[str]] = defaultdict(set)
    pdfs_por_banca: Counter[str] = Counter()
    for r in ok:
        por_banca[r.get("banca", "")].add(r.get("slug", ""))
        pdfs_por_banca[r.get("banca", "")] += 1
    falhas_por_motivo: Counter[str] = Counter(r.get("motivo", "?") for r in falhas)
    arquivos = [p for p in saida.rglob("*") if p.is_file()]
    tamanho = sum(p.stat().st_size for p in arquivos)

    print("===== RESUMO FINAL =====")
    print(f"Bancas com download: {len(por_banca)}")
    print(f"Provas distintas:    {len(provas)}")
    print(f"PDFs ok:             {len(ok)}")
    print(f"Falhas registradas:  {len(falhas)}")
    print(f"Arquivos na pasta:   {len(arquivos)}")
    print(f"Tamanho da pasta:    {tamanho / (1024 ** 2):.1f} MiB")
    if falhas_por_motivo:
        print("\nMotivos de falha:")
        for motivo, qtd in falhas_por_motivo.most_common(10):
            print(f"  {qtd:>6}  {motivo}")
    print("\nBanca -> provas / PDFs")
    print(f"{'BANCA':<38} {'PROVAS':>7} {'PDFS':>7}")
    for banca in sorted(por_banca, key=lambda b: -len(por_banca[b])):
        print(f"{banca[:38]:<38} {len(por_banca[banca]):>7} {pdfs_por_banca[banca]:>7}")
    return 0


def configurar_log(args) -> None:
    handlers: list[logging.Handler] = [logging.StreamHandler(sys.stdout)]
    if args.log:
        handlers.append(logging.FileHandler(args.log, mode="a", encoding="utf-8"))
    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s %(levelname)s %(message)s",
        datefmt="%Y-%m-%d %H:%M:%S",
        handlers=handlers,
    )


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    acao = p.add_mutually_exclusive_group()
    acao.add_argument("--descobrir-bancas", action="store_true", help="Varre o acervo e gera bancas.csv")
    acao.add_argument("--validar-tags", action="store_true", help="Valida 5 tags do bancas.csv")
    acao.add_argument("--resumo", action="store_true", help="Resumo local a partir do manifest.csv")
    origem = p.add_mutually_exclusive_group()
    origem.add_argument("--tag", nargs="+", help="Tags explicitas (ex.: cespe fcc)")
    origem.add_argument("--tags-arquivo", help="CSV com coluna 'tag' (ex.: bancas.csv)")
    p.add_argument("--max-por-tag", type=int, default=100, help="Limite de provas por banca (padrao: 100)")
    p.add_argument("--so", nargs="+", choices=("prova", "gabarito", "edital"), default=["prova", "gabarito"])
    p.add_argument("--saida", default="provas", help="Pasta de saida (padrao: provas)")
    p.add_argument("--bancas-saida", default="bancas.csv", help="CSV gerado na descoberta")
    p.add_argument("--verificar-top", type=int, default=200, help="Quantas candidatas verificar na descoberta")
    p.add_argument("--max-paginas", type=int, help="Limita paginas varridas (teste)")
    p.add_argument("--offset-bancas", type=int, default=0, help="Pula as N primeiras bancas (lotes)")
    p.add_argument("--limite-bancas", type=int, help="Processa apenas as N primeiras bancas (lotes)")
    p.add_argument("--modo-links", choices=("auto", "direto", "detalhe"), default="auto")
    p.add_argument("--delay", type=float, default=DELAY_PADRAO, help="Segundos minimos entre requisicoes")
    p.add_argument("--retry", type=int, default=3)
    p.add_argument("--log", help="Arquivo de log UTF-8 (append)")
    args = p.parse_args(argv)

    configurar_log(args)

    if not (args.descobrir_bancas or args.validar_tags or args.resumo or args.tag or args.tags_arquivo):
        p.print_help()
        return 1
    if args.max_por_tag < 1:
        p.error("--max-por-tag deve ser >= 1")

    try:
        if args.resumo:
            return resumir(args)
        req = Requisitador(delay=args.delay, retries=args.retry)
        if args.descobrir_bancas:
            return descobrir_bancas(args, req)
        if args.validar_tags:
            if not args.tags_arquivo:
                p.error("--validar-tags exige --tags-arquivo")
            return validar_tags(args, req)
        return coletar(args, req)
    except BloqueioSite as exc:
        log.critical("BLOQUEIO DETECTADO -- encerrando sem contornar: %s", exc)
        return 3
    except KeyboardInterrupt:
        log.warning("Interrompido pelo usuario; manifest permite retomar.")
        return 130


if __name__ == "__main__":
    sys.exit(main())
