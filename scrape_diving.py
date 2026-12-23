#!/usr/bin/env python3
"""Agente Diving – risultati dei tuffi (PDF ufficiali -> Notion) (scheda 89)

Versione 0.4 (23/12/2026) · fonti: PDF ufficiali di Omega e dei Giochi, non il sito World Aquatics
---------------------------------------------------------------------------
Legge le classifiche ufficiali delle gare elencate in gare_diving.csv e le scrive nel database Notion
«Agente Diving»: UNA RIGA PER TUFFATORE (o per COPPIA nel sincro) E PER GARA, con posizione e punteggio
di ogni fase.

Solo le 8 prove olimpiche: trampolino 3 m, piattaforma 10 m, sincro 3 m, sincro 10 m, uomini e donne.
Fuori: trampolino 1 m, prove miste, squadre, grandi altezze (High Diving), Junior, Master.

Il file gare_diving.csv (punto e virgola) dice quali gare leggere e dove:
    sigla;torneo;livello;tipo;indirizzo
    tipo «libro»   un solo PDF con tutte le classifiche della gara (indirizzo = il PDF)
    tipo «omega»   un PDF per ogni fase su omegatiming.com       (indirizzo = codice di 10 caratteri)
    tipo «giochi»  un PDF per ogni fase sul sito dei Giochi       (indirizzo = cartella dei report)
    tipo «csv»     righe trascritte in integrazioni_diving.csv    (indirizzo = pagina della fonte)
Per una gara nuova basta aggiungere una riga a quel file.

Regole:
- scrive SOLO righe nuove: non modifica e non cancella mai (regola 10 del README);
- una prova che non supera i controlli del lettore NON viene scritta: il rapporto la segnala come
  «DA CONTROLLARE» (una riga scritta non si corregge più);
- basta UNA fase pubblicata ma non letta (es. i preliminari) e la prova non si scrive: altrimenti in Notion
  finirebbero solo i finalisti. Se però il libro ha il riassunto ufficiale (tipo 74), le fasi si ricavano da lì;
- tra un PDF e l'altro aspetta 5 secondi; se un sito rifiuta la richiesta, l'agente smette di chiederla
  e NON cerca altre strade: le gare di quel sito si riprovano un altro giorno;
- russi e bielorussi neutrali (NAB e NAA nei PDF) diventano RUS e BLR;
- nel sincro i due nomi sono sempre in ordine alfabetico;
- ritirati (WD, DNF): scritti senza posizione; non partiti (DNS): non scritti;
- «ID univoco» = AQUA|<sigla gara>|<3M 10M S3M S10M>|<Gender>|<nomi senza accenti>|<NOC>.

Variabili (Secrets del repository): NOTION_TOKEN, NOTION_DATABASE_ID.
    In prova (DRY_RUN = true) possono mancare: l'agente legge i PDF e prepara solo il rapporto.
Variabili del workflow: DRY_RUN, DATA_INIZIO (AAAA-MM-GG), SOLO_GARA (sigla o parte del nome).
Risultati del lancio: rapporto_diving.txt, prova_diving.csv (punto e virgola, per Excel) e
pagine_da_controllare.txt (testo delle pagine non capite: serve a Claude per correggere il lettore).
"""

import csv
import os
import re
import sys
import time
import unicodedata
from collections import Counter
from datetime import datetime, timezone
from pathlib import Path

import requests

from lettore_pdf import PdfNonCapito, e_cognome, leggi_pagine, testo_pdf

# ====================================================================== IMPOSTAZIONI
VERSIONE = "0.4"
CARTELLA = Path(".")
FILE_GARE = CARTELLA / "gare_diving.csv"
FILE_INTEGRAZIONI = CARTELLA / "integrazioni_diving.csv"
PAUSA = float(os.getenv("PAUSA", "").strip() or 5)      # secondi tra una richiesta e l'altra ai siti
PAUSA_NOTION = 0.35         # secondi tra una scrittura e l'altra su Notion
TEMPO_MAX_MINUTI = float(os.getenv("TEMPO_MAX_MINUTI", "").strip() or 330)


def valore_campo(nome, predefinito=""):
    """Legge un campo del workflow. Nel campo va scritto solo il valore; tolgo comunque
    «solo_gara =» e le virgolette (errore già capitato con altri agenti, README §5)."""
    v = os.getenv(nome, "") or ""
    v = re.sub(rf"^\s*{nome}\s*[:=]\s*", "", v, flags=re.I).strip().strip("'\"").strip()
    return v or predefinito


NOTION_TOKEN = os.getenv("NOTION_TOKEN", "").strip()
_grezzo = os.getenv("NOTION_DATABASE_ID", "").strip().replace("-", "")
_trovato = re.search(r"[0-9a-fA-F]{32}", _grezzo)      # accetta anche il link completo
DATABASE_ID = _trovato.group(0) if _trovato else _grezzo
DRY_RUN = valore_campo("DRY_RUN", "true").lower() != "false"
DATA_INIZIO = valore_campo("DATA_INIZIO", "2025-01-01")
SOLO_GARA = valore_campo("SOLO_GARA")

# Sigla della prova -> «Specialità» in Notion
PROVE = {"3M": "3m Springboard", "10M": "10m Platform",
         "S3M": "Synch 3m Springboard", "S10M": "Synch 10m Platform"}
GENERI = ("Men", "Women")
FASI = ("prel", "semi", "fin")
NOMI_FASE = (("fin", "Finale"), ("semi", "Semifinale"), ("prel", "Preliminari"))

# Pezzi degli indirizzi di Omega: https://www.omegatiming.com/File/<gara><genere><prova><fase>FFFFFFFFFFFFFF02.pdf
OMEGA = "https://www.omegatiming.com/File/"
OMEGA_GENERE = {"Men": "01", "Women": "02"}
OMEGA_PROVA = {"3M": "07", "10M": "0D", "S3M": "13", "S10M": "19"}
OMEGA_FASE = {"prel": "01", "semi": "02", "fin": "04"}

# Atleti neutrali: NAB = russi, NAA = bielorussi
NEUTRALI = {"NAB": "RUS", "NAA": "BLR"}
NEUTRALI_IGNOTI = {"AIN", "NIA", "ANA", "NEU"}      # non dicono il paese: la riga non si scrive

LIVELLI = ["Giochi Olimpici", "Campionati del Mondo", "Coppa del Mondo",
           "Campionati continentali", "Giochi multisport"]

# Nomi ESATTI delle colonne del database (scheda 89 §7.1)
COLONNE = {
    "titolo": "Riga", "atleta": "Atleta", "noc": "NOC", "gender": "Gender",
    "specialita": "Specialità", "posizione": "Posizione", "stato": "Stato", "fase": "Fase raggiunta",
    "fin_pos": "Finale pos", "fin_punti": "Finale punti",
    "semi_pos": "Semifinale pos", "semi_punti": "Semifinale punti",
    "prel_pos": "Preliminari pos", "prel_punti": "Preliminari punti",
    "partenti": "Partenti", "torneo": "Torneo", "livello": "Livello", "data": "Data",
    "fonte": "Fonte", "uid": "ID univoco",
}
NUMERI = ("posizione", "fin_pos", "fin_punti", "semi_pos", "semi_punti", "prel_pos", "prel_punti", "partenti")
TESTI = ("atleta", "noc", "uid")
SCELTE = ("gender", "specialita", "stato", "fase", "torneo", "livello")

NOTION_HEADERS = {
    "Authorization": f"Bearer {NOTION_TOKEN}",
    "Notion-Version": "2022-06-28",          # stessa versione degli altri agenti dei risultati
    "Content-Type": "application/json",
}

INIZIO_LANCIO = time.time()
righe_rapporto = []
sessione = requests.Session()
sessione.headers.update({
    # ci presentiamo per quello che siamo: un programma, con il link al progetto
    "User-Agent": f"agente-diving-LA28/{VERSIONE} (+https://github.com/vier80/agente-diving)",
    "Accept": "application/pdf",
})
richieste_fatte = 0
errori_sito = []
assenze = {}                  # PDF che non esistono: {indirizzo: risposta del sito}
non_si_sa = {}                # PDF non ottenuti per un guasto o un rifiuto: {indirizzo: motivo}
testi_da_controllare = []     # testo delle pagine non capite, per pagine_da_controllare.txt
siti_chiusi = set()           # siti che ci hanno rifiutato: non li interrogo più in questo lancio


# ====================================================================== PICCOLI AIUTI
def log(testo=""):
    """Stampa nel log di GitHub e conserva la riga per il rapporto."""
    print(testo, flush=True)
    righe_rapporto.append(str(testo))


def minuti():
    return (time.time() - INIZIO_LANCIO) / 60


def pulisci(testo):
    """Toglie tabulazioni e spazi doppi."""
    return re.sub(r"\s+", " ", str(testo) if testo is not None else "").strip()


def chiave_nome(nome):
    """«MÜLLER Jette» -> «JETTE MULLER»: senza accenti, trattini e ordine delle parole."""
    s = unicodedata.normalize("NFKD", nome)
    s = "".join(c for c in s if not unicodedata.combining(c)).upper()
    return " ".join(sorted(re.findall(r"[A-Z0-9']+", s)))


def intero(v):
    """«12» -> 12, «=3» -> 3 (alla pari), vuoto -> None."""
    s = pulisci(v).lstrip("=")
    return int(s) if s.isdigit() else None


def decimale(v):
    s = pulisci(v)
    return round(float(s), 2) if re.fullmatch(r"\d+(\.\d+)?", s) else None



# ====================================================================== LETTURA DEI PDF
def scarica(url):
    """Scarica un PDF. Restituisce i byte, oppure None se quel PDF non esiste.
    Se il sito rifiuta la connessione o risponde «vietato» a un PDF che dovrebbe esserci, lo segno in
    siti_chiusi e non insisto: aggirare un blocco non è compito di questo agente."""
    global richieste_fatte
    sito = url.split("/")[2]
    if sito in siti_chiusi:
        non_si_sa[url] = "sito chiuso in questo lancio"
        return None
    non_si_sa[url] = "nessuna risposta"
    for tentativo in (1, 2):
        try:
            r = sessione.get(url, timeout=90)
            richieste_fatte += 1
            time.sleep(PAUSA)
        except requests.RequestException as e:
            time.sleep(30)
            if tentativo == 2:
                siti_chiusi.add(sito)
                errori_sito.append(f"{sito} non risponde ({type(e).__name__}): mi fermo con questo sito")
            continue
        if r.status_code == 200 and r.content[:5] == b"%PDF-":
            non_si_sa.pop(url)
            return r.content
        non_si_sa[url] = f"HTTP {r.status_code}, {r.headers.get('Content-Type', 'tipo sconosciuto')}"
        if r.status_code == 429 or (r.status_code == 403 and "omegatiming" in sito):
            siti_chiusi.add(sito)
            errori_sito.append(f"{sito} rifiuta le richieste (HTTP {r.status_code}): mi fermo con questo sito")
            return None
        if r.status_code >= 500 and tentativo == 1:
            time.sleep(30)
            continue
        if r.status_code >= 500:
            errori_sito.append(f"{url}: HTTP {r.status_code}")
            return None
        assenze[url] = non_si_sa.pop(url)
        return None        # Omega risponde con una pagina vuota e i Giochi con 403/404 quando il PDF non c'è
    return None


def pdf_della_gara(gara):
    """Tutti i PDF da provare per una gara: [(indirizzo, prova, Gender, fase)]; per un libro ce n'è uno solo."""
    base = gara["indirizzo"]
    if gara["tipo"] == "libro":
        return [(base, None, None, None)]
    elenco = []
    for prova in PROVE:
        for gender in GENERI:
            for fase in ("fin", "prel", "semi"):
                if gara["tipo"] == "omega":
                    url = (f"{OMEGA}{base}{OMEGA_GENERE[gender]}{OMEGA_PROVA[prova]}{OMEGA_FASE[fase]}"
                           "FFFFFFFFFFFFFF02.pdf")
                else:
                    coppia = prova.startswith("S")
                    evento = f"DIV{gender[0]}{prova.lstrip('S')}{'TEAM2' if coppia else ''}".ljust(22, "-")
                    codice = {"fin": "FNL-", "prel": "PREL", "semi": "SFNL"}[fase]
                    url = f"{base.rstrip('/')}/ENG.{evento}{codice}000100--.C73{'D' if coppia else 'A'}_1_0.pdf"
                elenco.append((url, prova, gender, fase))
    return elenco


def leggi_pdf_gara(gara):
    """Scarica e legge i PDF. Restituisce le prove e l'elenco dei problemi generali. Ogni prova è
    {"fasi": {fase: classifica}, "riassunto": ..., "fonte": indirizzo, "testi": pagine del PDF,
     "non_lette": {fase: [problemi]}}  dove «non_lette» = fasi che esistono ma che non ho potuto leggere."""
    prove, problemi, senza_finale = {}, [], set()

    def voce_di(p, g, url):
        return prove.setdefault((p, g), {"fasi": {}, "riassunto": None, "fonte": url, "testi": [], "non_lette": {}})

    for url, prova, gender, fase in pdf_della_gara(gara):
        if (prova, gender) in senza_finale:            # niente finale = prova non disputata: non cerco altro
            continue
        contenuto = scarica(url)
        if contenuto is None:
            if fase is None:
                problemi.append(f"il libro non si scarica ({non_si_sa.get(url) or assenze.get(url)}): {url}")
            elif url in non_si_sa:                     # guasto o rifiuto: la fase potrebbe esserci
                voce_di(prova, gender, url)["non_lette"][fase] = [f"PDF non ottenuto ({non_si_sa[url]}) · {url}"]
            elif fase == "fin":
                senza_finale.add((prova, gender))
            continue
        try:
            testi = testo_pdf(contenuto)
            classifiche, errori = leggi_pagine(testi)
        except Exception as e:                         # PDF rovinato: lo segnalo e vado avanti
            guasto = f"PDF non leggibile ({type(e).__name__}: {e}) · {url}"
            if prova:
                voce_di(prova, gender, url)["non_lette"][fase] = [guasto]
            else:
                problemi.append(guasto)
            continue
        for (p, g, f, tipo), c in classifiche.items():
            voce = voce_di(p, g, url)
            voce["testi"] = testi
            if tipo == "74":
                voce["riassunto"] = c
            elif f not in voce["fasi"] or tipo in ("73A", "73D"):      # la classifica vince sul dettaglio
                voce["fasi"][f] = c
            if f == "fin":
                voce["fonte"] = url
        for e in errori:
            voce = voce_di(e["prova"], e["gender"], url)
            voce["non_lette"].setdefault(e["fase"], []).append(f"{e['testo']} · {url}")
            voce.setdefault("pagine_no", {}).setdefault(e["fase"], []).extend((url, n, testi[n - 1]) for n in e["pagine"])
        if prova and not classifiche and not errori:   # PDF senza neanche una pagina riconosciuta
            voce = voce_di(prova, gender, url)
            voce["non_lette"][fase] = [f"nessuna classifica riconosciuta · {url}"]
            voce.setdefault("pagine_no", {})[fase] = [(url, 1, testi[0] if testi else "")]
    for voce in prove.values():                        # il dettaglio non letto non conta se ho la classifica
        for f in list(voce["non_lette"]):
            if f in voce["fasi"]:
                del voce["non_lette"][f]
    return prove, problemi


# ====================================================================== DALLE FASI ALLA GARA
def stesso(a, b):
    """Stesso atleta (o stessa coppia) scritto in modo un po' diverso: «WESEMANN Moritz» e «WESEMANN Moritz
    Linus», il nome tagliato del riassunto «EIKERMANN GREGORCHUK», oppure abbreviato: «ANTOLINO PACHECO
    Valeria A.» e «ANTOLINO PACHECO Valeria Angelina»."""
    if len(a) != len(b):
        return False

    def parole(nome):                                  # come chiave_nome, ma tengo il punto delle abbreviazioni
        s = unicodedata.normalize("NFKD", nome)
        return re.findall(r"[A-Z0-9']+\.?", "".join(c for c in s if not unicodedata.combining(c)).upper())

    def uguali(p, q):
        return (p.rstrip(".") == q.rstrip(".") or (p.endswith(".") and q.startswith(p[:-1]))
                or (q.endswith(".") and p.startswith(q[:-1])))

    def compatibili(x, y):                             # ogni parola del nome più corto è anche nell'altro
        corto, lungo = sorted((parole(x), parole(y)), key=len)
        return all(any(uguali(p, q) for q in lungo) for p in corto)
    return all(compatibili(x, y) for x, y in zip(sorted(a), sorted(b)))


def trova(nomi, noc, righe):
    """La riga dello stesso atleta in un elenco: prima il nome identico, poi quello simile se è uno solo."""
    uguali = [r for r in righe if r["noc"] == noc and r["nomi"] == nomi]
    simili = uguali or [r for r in righe if r["noc"] == noc and stesso(r["nomi"], nomi)]
    if len(simili) > 1:
        raise PdfNonCapito(f"più atleti possibili per {' / '.join(nomi)} ({noc})")
    return simili[0] if simili else None


def vuota(nomi, noc):
    return {"nomi": nomi, "noc": noc, "stato": "", **{f"{f}_{c}": None for f in FASI for c in ("pos", "punti")}}


def unisci_fasi(voce):
    """Una riga per atleta con le tre fasi. Se c'è il riassunto ufficiale lo uso anche come controllo."""
    fasi, righe = voce["fasi"], []
    if "fin" not in fasi:
        raise PdfNonCapito("manca la classifica della finale")
    for f in FASI:                                     # in ordine: chi è in finale era già nelle altre fasi
        gia_letti = bool(righe)                        # c'era una fase prima di questa?
        for r in (fasi.get(f) or {}).get("righe", []):
            riga = trova(r["nomi"], r["noc"], righe)
            if riga is None:
                if gia_letti:
                    raise PdfNonCapito(f"{' / '.join(r['nomi'])} è in {f} ma non nella fase precedente")
                riga = vuota(r["nomi"], r["noc"])
                righe.append(riga)
            elif len(" ".join(r["nomi"])) > len(" ".join(riga["nomi"])):
                riga["nomi"] = r["nomi"]               # tengo il nome più completo
            riga[f"{f}_pos"], riga[f"{f}_punti"] = r["pos"], r["punti"]
            if r["stato"]:
                riga["stato"], riga["_fase_stato"] = r["stato"], f
    in_semi = [r for r in righe if r["semi_punti"] is not None]
    if len(in_semi) == 6:                              # Super Final, due gruppi da 3: posto dai punti
        for r in in_semi:
            r["semi_pos"] = 1 + sum(x["semi_punti"] > r["semi_punti"] for x in in_semi)
    return righe


def nome_completo(nome, noc, testi):
    """Nel riassunto i nomi lunghi sono tagliati («EIKERMANN GREGORCHUK»): cerco nelle altre pagine del libro
    lo stesso cognome seguito dal nome proprio e dalla nazione."""
    trovati = {nome}
    modello = re.compile(rf"{re.escape(nome)}((?:[ ][A-ZÀ-Ý][a-zà-ÿ'.-]+)*)\s*{noc}\b")
    for t in testi:
        for m in modello.finditer(re.sub(r"\s+", " ", t)):
            trovati.add(nome + m.group(1))
    scelto = max(trovati, key=len)
    if any(not scelto.startswith(x) for x in trovati) or all(e_cognome(p) is not False for p in scelto.split()):
        raise PdfNonCapito(f"nome tagliato nel riassunto e non trovato altrove: {nome} ({noc})")
    return scelto


def dal_riassunto(voce):
    """Righe con le tre fasi ricavate dal riassunto ufficiale (tipo 74), quando le pagine di una fase non si
    leggono (Super Final: sfide Head-to-Head e due semifinali). I punti sono quelli ufficiali; il posto nella
    fase si calcola dai punti. La finale, se è stata letta anche dalla sua pagina, deve essere uguale."""
    righe = []
    for u in voce["riassunto"]["righe"]:
        r = vuota([nome_completo(u["nomi"][0], u["noc"], voce["testi"])], u["noc"])
        r["stato"] = u["stato"]
        for f, p in u["punti_fasi"].items():
            r[f"{f}_punti"] = p
        righe.append(r)
    for f in FASI:
        punti = [r[f"{f}_punti"] for r in righe if r[f"{f}_punti"] is not None and not r["stato"]]
        for r in righe:
            if r[f"{f}_punti"] is not None and not r["stato"]:
                r[f"{f}_pos"] = 1 + sum(p > r[f"{f}_punti"] for p in punti)
    finale = voce["fasi"].get("fin")
    if finale:
        for x in finale["righe"]:
            r = trova(x["nomi"], x["noc"], righe)
            if r is None or (r["fin_pos"], r["fin_punti"]) != (x["pos"], x["punti"]):
                raise PdfNonCapito(f"{x['nomi'][0]}: la finale non coincide con il riassunto")
    return righe


def controlla_riassunto(righe, riassunto):
    """Confronta posizioni e punti calcolati con il riassunto ufficiale (tipo 74), quando c'è."""
    if riassunto is None:
        return
    if len(riassunto["righe"]) != len(righe):
        raise PdfNonCapito(f"{len(righe)} atleti nelle fasi, {len(riassunto['righe'])} nel riassunto")
    for u in riassunto["righe"]:
        r = trova(u["nomi"], u["noc"], righe)
        if r is None:
            raise PdfNonCapito(f"{u['nomi'][0]} è nel riassunto ma non nelle fasi")
        if u["pos"] != r.get("posizione"):
            raise PdfNonCapito(f"{u['nomi'][0]}: {u['pos']}° nel riassunto, {r.get('posizione')}° calcolato")
        for f, p in u["punti_fasi"].items():
            if r[f"{f}_punti"] != p:
                raise PdfNonCapito(f"{u['nomi'][0]}, {f}: {p} nel riassunto, {r[f + '_punti']} nella fase")


def classifica(righe):
    """Calcola «Posizione» e «Fase raggiunta». Prima i finalisti, poi chi si è fermato in semifinale, poi
    chi si è fermato nei preliminari. Nella Super Final le semifinali sono due gruppi da 3, quindi due
    atleti hanno lo stesso posto: tra loro decide il punteggio. Alla pari in tutto = stessa posizione.
    Chi si ritira (WD) non ha posizione, ma occupa il posto nella sua fase."""
    base, restanti = 0, list(righe)
    for f, nome in NOMI_FASE:
        gruppo = [r for r in restanti if r[f"{f}_pos"] is not None or r[f"{f}_punti"] is not None
                  or r.get("_fase_stato") == f]

        def ordine(r):
            return (r[f"{f}_pos"], -(r[f"{f}_punti"] or 0))
        in_gara = [r for r in gruppo if r[f"{f}_pos"] is not None]
        for r in gruppo:
            r["fase"] = nome
            r["posizione"] = (base + 1 + sum(ordine(x) < ordine(r) for x in in_gara)) if r in in_gara else None
        base += len(gruppo)
        restanti = [r for r in restanti if r not in gruppo]
    return sorted(righe, key=lambda r: (r["posizione"] is None, r["posizione"] or 0))


def righe_prova(gara, prova, gender, grezze, data, fonte, riassunto, note):
    """Righe pronte per Notion di una prova (una classifica)."""
    specialita, sigla = PROVE[prova], gara["sigla"]
    assenti = [r for r in grezze if r["stato"] in ("", "DNS") and all(r[f"{f}_punti"] is None for f in FASI)]
    blocco = classifica([r for r in grezze if r not in assenti])
    for r in assenti:                                  # servono solo per il confronto con il riassunto
        r["posizione"] = None
    controlla_riassunto(blocco + assenti, riassunto)
    if assenti:
        note.append(f"{gender} {prova}: non partiti (non scritti): " + ", ".join(" / ".join(r["nomi"]) for r in assenti))
    pronte = []
    for r in blocco:
        nomi = sorted(r["nomi"], key=chiave_ordine)
        nome = " / ".join(nomi)
        noc = NEUTRALI.get(r["noc"], r["noc"])
        if noc in NEUTRALI_IGNOTI:
            raise PdfNonCapito(f"{nome} ha NOC «{noc}»: paese da stabilire")
        chiave = "+".join(sorted(chiave_nome(n) for n in nomi))
        pronte.append({
            COLONNE["titolo"]: f"{nome} · {specialita} · {gara['torneo']}", COLONNE["atleta"]: nome,
            COLONNE["noc"]: noc, COLONNE["gender"]: gender,
            COLONNE["specialita"]: specialita, COLONNE["posizione"]: r["posizione"], COLONNE["stato"]: r["stato"],
            COLONNE["fase"]: r["fase"],
            **{COLONNE[f"{f}_{c}"]: r[f"{f}_{c}"] for f in FASI for c in ("pos", "punti")},
            COLONNE["partenti"]: len(blocco), COLONNE["torneo"]: gara["torneo"], COLONNE["livello"]: gara["livello"],
            COLONNE["data"]: data, COLONNE["fonte"]: fonte,
            # ID univoco: NON va mai cambiato (creerebbe doppioni)
            COLONNE["uid"]: f"AQUA|{sigla}|{prova}|{gender}|{chiave}|{noc}",
        })
    return pronte


def chiave_ordine(nome):
    """Per l'ordine alfabetico senza accenti."""
    return unicodedata.normalize("NFKD", nome).encode("ascii", "ignore").decode().upper()


def elenco_gare():
    """Le gare di gare_diving.csv, controllate."""
    if not FILE_GARE.exists():
        sys.exit("ERRORE: manca gare_diving.csv nel repository.")
    with open(FILE_GARE, encoding="utf-8-sig", newline="") as f:
        gare = [{k: pulisci(v) for k, v in r.items()} for r in csv.DictReader(f, delimiter=";")]
    for g in gare:
        if g["tipo"] not in ("libro", "omega", "giochi", "csv") or g["livello"] not in LIVELLI or "," in g["torneo"]:
            sys.exit(f"ERRORE: gare_diving.csv, gara «{g['sigla']}»: tipo, livello o nome non validi.")
    if len({g["sigla"] for g in gare}) != len(gare):
        sys.exit("ERRORE: gare_diving.csv ha due gare con la stessa sigla.")
    return [g for g in gare if not SOLO_GARA or SOLO_GARA.lower() == g["sigla"].lower()
            or SOLO_GARA.lower() in g["torneo"].lower()]


def leggi_csv_gara(gara):
    """Prove di una gara trascritta in integrazioni_diving.csv, nella stessa forma dei PDF. Colonne:
    sigla;data;prova;gender;atleta;noc;prel_pos;prel_punti;semi_pos;semi_punti;fin_pos;fin_punti;stato"""
    prove = {}
    if not FILE_INTEGRAZIONI.exists():
        return prove, ["manca integrazioni_diving.csv"]
    with open(FILE_INTEGRAZIONI, encoding="utf-8-sig", newline="") as f:
        for x in csv.DictReader(f, delimiter=";"):
            if x["sigla"] != gara["sigla"]:
                continue
            voce = prove.setdefault((x["prova"], x["gender"]),
                                    {"righe": [], "data": x["data"], "fonte": gara["indirizzo"], "riassunto": None})
            r = vuota([pulisci(n) for n in x["atleta"].split("/")], x["noc"])
            r["stato"] = x["stato"]
            for fase in FASI:
                r[f"{fase}_pos"], r[f"{fase}_punti"] = intero(x[f"{fase}_pos"]), decimale(x[f"{fase}_punti"])
            voce["righe"].append(r)
    return prove, [] if prove else [f"nessuna riga per {gara['sigla']} in integrazioni_diving.csv"]


def leggi_gara(gara):
    """Righe di una gara, note per il rapporto, problemi da controllare."""
    righe, note = [], []
    prove, problemi = leggi_csv_gara(gara) if gara["tipo"] == "csv" else leggi_pdf_gara(gara)
    for prova in PROVE:
        for gender in GENERI:
            voce = prove.get((prova, gender))
            if voce is None:
                testo = f"{gender} {PROVE[prova]}: nessuna classifica"
                # ai Giochi alcune prove non si disputano; nelle altre gare invece ci devono essere tutte
                (note if gara["livello"] == "Giochi multisport" else problemi).append(testo)
                continue
            non_lette = voce.get("non_lette", {})
            try:
                if "righe" in voce:                    # dal CSV
                    grezze, data = voce["righe"], voce["data"]
                elif non_lette and voce["riassunto"] and not prova.startswith("S"):
                    grezze = dal_riassunto(voce)
                    data = (voce["fasi"].get("fin") or voce["riassunto"])["data"]
                    note.append(f"{gender} {prova}: fasi ricavate dal riassunto ufficiale")
                elif non_lette:
                    raise PdfNonCapito("fasi pubblicate ma non lette: " + ", ".join(sorted(non_lette)))
                else:
                    grezze, data = unisci_fasi(voce), voce["fasi"]["fin"]["data"]
                    if not prova.startswith("S") and "prel" not in voce["fasi"]:
                        note.append(f"{gender} {prova}: solo finale, nessun preliminare pubblicato")
                righe += righe_prova(gara, prova, gender, grezze, data, voce["fonte"], voce["riassunto"], note)
            except PdfNonCapito as e:
                problemi.append(f"{gender} {PROVE[prova]}: {e} (prova NON scritta) · {voce['fonte']}")
                problemi += [f"    {x}" for elenco in non_lette.values() for x in elenco]
                for pagine in voce.get("pagine_no", {}).values():
                    testi_da_controllare.extend(p for p in pagine if p not in testi_da_controllare)
    righe = [r for r in righe if r["Data"] >= DATA_INIZIO]
    return righe, note, [f"{gara['torneo']}: {p}" for p in problemi]


# ====================================================================== NOTION
class ErroreServer(RuntimeError):
    """Notion occupato o in errore: la scrittura potrebbe essere riuscita lo stesso."""


def notion(metodo, percorso, **kwargs):
    """Chiamata all'API di Notion. Le letture si riprovano da sole; le scritture (POST /pages) no,
    perché dopo un errore del server la riga potrebbe esserci già: decide crea_riga()."""
    scrittura = percorso == "/pages"
    r = None
    for tentativo in range(5):
        r = requests.request(metodo, "https://api.notion.com/v1" + percorso,
                             headers=NOTION_HEADERS, timeout=60, **kwargs)
        if r.status_code == 429 or (r.status_code >= 500 and not scrittura):
            time.sleep(float(r.headers.get("Retry-After", 2)) + tentativo)
            continue
        break
    if r.status_code >= 500:
        raise ErroreServer(f"Notion ha risposto {r.status_code}")
    if r.status_code == 404:
        raise RuntimeError("Notion non trova il database: aprilo, ••• → Connessioni, "
                           "aggiungi la connessione «Agente Squash».")
    if not r.ok:
        raise RuntimeError(f"Notion ha risposto {r.status_code}: {r.text[:400]}")
    return r.json()


def controlla_colonne():
    """Si ferma se nel database manca una colonna con il nome esatto della scheda 89."""
    props = notion("GET", f"/databases/{DATABASE_ID}")["properties"]
    mancanti = [c for c in COLONNE.values() if c not in props]
    if mancanti:
        sys.exit("ERRORE: nel database non trovo le colonne: " + ", ".join(mancanti)
                 + ". Colonne presenti: " + ", ".join(props))


LIMITE_NOTION = 10000   # una ricerca dell'API restituisce al massimo 10.000 righe (regola 11 del README)
PER_ID = {"property": COLONNE["uid"], "direction": "ascending"}
PER_CREAZIONE = {"timestamp": "created_time", "direction": "ascending"}


def righe_notion(filtro, ordine):
    """Tutte le righe di una ricerca, pagina per pagina: (ID univoco, nome dell'atleta)."""
    n, cursore = 0, None
    while True:
        corpo = {"page_size": 100, "filter": filtro, "sorts": [ordine]}
        if cursore:
            corpo["start_cursor"] = cursore
        dati = notion("POST", f"/databases/{DATABASE_ID}/query", json=corpo)
        for pagina in dati["results"]:
            n += 1
            valori = []
            for k in ("uid", "atleta"):
                parti = (pagina["properties"].get(COLONNE[k]) or {}).get("rich_text") or []
                valori.append("".join(x.get("plain_text", "") for x in parti))
            yield tuple(valori)
        if not dati.get("has_more"):
            break
        cursore = dati["next_cursor"]
    if n >= LIMITE_NOTION:
        sys.exit(f"ERRORE: una lettura ha {n} righe, il limite di Notion. Va divisa ancora.")


def gia_in_notion():
    """Legge le righe già scritte a blocchi (Livello × Gender), ogni blocco DUE volte in due ordini
    diversi: Notion a volte nasconde qualche riga e quali dipende dall'ordine (README, regola 12)."""
    ids = set()
    for livello in LIVELLI:
        for gender in GENERI:
            filtro = {"and": [{"property": COLONNE["livello"], "select": {"equals": livello}},
                              {"property": COLONNE["gender"], "select": {"equals": gender}}]}
            for ordine in (PER_ID, PER_CREAZIONE):
                ids.update(uid for uid, _ in righe_notion(filtro, ordine))
    ids.discard("")
    return ids


def classifica_di(r):
    """Inizio dell'ID univoco, uguale per tutte le righe della stessa classifica."""
    return "|".join(r["ID univoco"].split("|")[:4]) + "|"


def crea_riga(r):
    """Scrive una riga nuova (non modifica e non cancella mai righe esistenti)."""
    props = {COLONNE["titolo"]: {"title": [{"text": {"content": r[COLONNE["titolo"]][:2000]}}]},
             COLONNE["data"]: {"date": {"start": r[COLONNE["data"]]}},
             COLONNE["fonte"]: {"url": r[COLONNE["fonte"]] or None}}
    for k in TESTI:
        v = r[COLONNE[k]]
        props[COLONNE[k]] = {"rich_text": [{"text": {"content": str(v)[:2000]}}] if v else []}
    for k in SCELTE:
        v = r[COLONNE[k]]
        props[COLONNE[k]] = {"select": {"name": str(v).replace(",", " ")[:100]} if v else None}
    for k in NUMERI:
        props[COLONNE[k]] = {"number": r[COLONNE[k]]}
    for tentativo in range(1, 5):
        try:
            notion("POST", "/pages", json={"parent": {"database_id": DATABASE_ID}, "properties": props})
            return
        except (ErroreServer, requests.ConnectionError, requests.Timeout) as e:
            time.sleep(5 * tentativo)
            filtro = {"property": COLONNE["uid"], "rich_text": {"equals": r["ID univoco"]}}
            if any(True for _ in righe_notion(filtro, PER_CREAZIONE)):
                return                                         # era stata scritta lo stesso
            if tentativo == 4:
                raise RuntimeError(f"riga non scritta dopo 4 tentativi: {e}") from e


SOGLIA_NASCOSTE = 5     # se a una classifica già scritta mancano così poche righe, forse Notion le nasconde


def segna_esiti(righe, ids, visti):
    """Decide per ogni riga se è nuova, già scritta, ripetuta o da controllare."""
    for prefisso in dict.fromkeys(classifica_di(r) for r in righe):
        blocco = [r for r in righe if classifica_di(r) == prefisso]
        if ids and any(r["ID univoco"] not in ids for r in blocco):
            # ultimo controllo prima di scrivere: rileggo solo questa classifica
            filtro = {"property": COLONNE["uid"], "rich_text": {"starts_with": prefisso}}
            ids.update(uid for uid, _ in righe_notion(filtro, PER_CREAZIONE))
        for r in blocco:
            uid = r["ID univoco"]
            visti[uid] += 1
            if visti[uid] > 1:
                r["Esito"] = "ripetuta nel lancio (non scritta)"
            elif uid in ids:
                r["Esito"] = "già in Notion"
            else:
                r["Esito"] = "nuova"
        nuove = [r for r in blocco if r["Esito"] == "nuova"]
        if any(r["Esito"] == "già in Notion" for r in blocco) and 0 < len(nuove) <= SOGLIA_NASCOSTE:
            for r in nuove:
                r["Esito"] = "da controllare (non scritta)"


# ====================================================================== GIRO COMPLETO
COLONNE_CSV = ["ID univoco", "Torneo", "Livello", "Data", "Gender", "Specialità", "Posizione", "Stato", "Atleta",
               "NOC", "Fase raggiunta", "Finale pos", "Finale punti", "Semifinale pos",
               "Semifinale punti", "Preliminari pos", "Preliminari punti", "Partenti", "Fonte", "Esito"]


def main():
    log(f"Agente Diving {VERSIONE} · {datetime.now(timezone.utc):%d/%m/%Y %H:%M} UTC · "
        f"{'PROVA (non scrive su Notion)' if DRY_RUN else 'LANCIO VERO'} · dal {DATA_INIZIO}"
        + (f" · solo gara «{SOLO_GARA}»" if SOLO_GARA else ""))
    if not re.fullmatch(r"\d{4}-\d{2}-\d{2}", DATA_INIZIO):
        sys.exit(f"ERRORE: DATA_INIZIO deve essere AAAA-MM-GG (ho ricevuto «{DATA_INIZIO}»).")

    # 1. Notion: controllo delle colonne e lettura delle righe già scritte
    ids = set()
    if NOTION_TOKEN and DATABASE_ID:
        controlla_colonne()
        ids = gia_in_notion()
        log(f"Righe già in Notion: {len(ids):,}")
    elif not DRY_RUN:
        sys.exit("ERRORE: mancano NOTION_TOKEN o NOTION_DATABASE_ID (Secrets del repository).")
    else:
        log("Notion non letto (prova senza Secrets): tutte le righe risultano nuove.")

    # 2. Elenco delle gare
    gare = elenco_gare()
    log(f"Gare da leggere: {len(gare)}\n")
    if not gare:
        log("Nessuna gara scelta: controlla SOLO_GARA.")

    tutte, visti, scritte, errori_notion, fermato, aperte = [], Counter(), 0, 0, False, []

    def lavora(righe, note, da_integrare, intestazione):
        """Scrive le righe nuove di una gara e aggiorna il rapporto."""
        nonlocal scritte, errori_notion
        aperte.extend(da_integrare)
        segna_esiti(righe, ids, visti)
        if not DRY_RUN:
            for r in righe:
                if r["Esito"] != "nuova":
                    continue
                try:
                    crea_riga(r)
                    scritte += 1
                    r["Esito"] = "scritta"
                    time.sleep(PAUSA_NOTION)
                except (RuntimeError, requests.RequestException) as e:
                    errori_notion += 1
                    r["Esito"] = f"ERRORE: {e}"[:200]
                    log(f"      Errore Notion: {e}")
        tutte.extend(righe)
        log(f"· {intestazione} · righe {len(righe)}, nuove {sum(r['Esito'] in ('nuova', 'scritta') for r in righe)}")
        for prefisso in dict.fromkeys(classifica_di(r) for r in righe):
            blocco = [r for r in righe if classifica_di(r) == prefisso]
            log(f"    {blocco[0]['Gender']} {blocco[0]['Specialità']}: {len(blocco)} · " + ", ".join(
                f"{r['Atleta']} {r['Finale punti']}" for r in blocco if (r["Posizione"] or 99) <= 3))
        for n in note:
            log(f"    nota: {n}")

    # 3. Lettura delle classifiche e scrittura delle righe nuove
    for g in gare:
        if minuti() > TEMPO_MAX_MINUTI:
            log(f"\n⏱ Limite di {TEMPO_MAX_MINUTI:.0f} minuti: mi fermo, il prossimo lancio riprende da qui.")
            fermato = True
            break
        righe, note, da_integrare = leggi_gara(g)
        lavora(righe, note, da_integrare, f"{g['torneo']} [{g['livello']}, {g['sigla']}]")

    # 4. Rapporto
    with open(CARTELLA / "prova_diving.csv", "w", newline="", encoding="utf-8-sig") as f:
        w = csv.DictWriter(f, fieldnames=COLONNE_CSV, delimiter=";", extrasaction="ignore")
        w.writeheader()
        w.writerows(tutte)

    def conta(chiave):
        return " · ".join(f"{k} {v:,}" for k, v in Counter(r[chiave] for r in tutte if r[chiave]).most_common())

    log("\n" + "=" * 70)
    log(f"Gare con risultati: {len({r['Torneo'] for r in tutte})} su {len(gare)} lette · righe: {len(tutte):,}"
        f" · nuove: {sum(r['Esito'] in ('nuova', 'scritta') for r in tutte):,} · scritte: {scritte:,}"
        f" · errori Notion: {errori_notion}")
    log(f"Per livello: {conta('Livello')}")
    log(f"Per genere: {conta('Gender')}")
    log(f"Per specialità: {conta('Specialità')}")
    log(f"Per fase raggiunta: {conta('Fase raggiunta')}")
    log(f"Stati: {conta('Stato') or 'nessuno'}")
    log(f"Classifiche: {len({classifica_di(r) for r in tutte})} · righe con Posizione 1: "
        f"{sum(r['Posizione'] == 1 for r in tutte)} (uguali, salvo un oro a pari merito)")
    log(f"Tuffatori diversi: {len({(chiave_nome(n), r['NOC']) for r in tutte for n in r['Atleta'].split(' / ')})}")
    log(f"ID univoci ripetuti nel lancio: {sum(v > 1 for v in visti.values())} (deve essere 0)")
    for esito in ("da controllare (non scritta)",):
        strane = [r for r in tutte if r["Esito"] == esito]
        log(f"{esito}: {len(strane)}")
        for r in strane:
            log(f"  ⚠ {r['Riga']}")
    log(f"DA CONTROLLARE: {sum('(prova NON scritta)' in a for a in aperte)} prove non scritte · {len(aperte)} segnalazioni")
    for a in aperte:
        log(f"  ⚠ {a}")
    italiani = [r for r in tutte if r["NOC"] == "ITA" and r["Posizione"]]
    log(f"Italia: {len(italiani)} righe con posizione · migliori piazzamenti:")
    for r in sorted(italiani, key=lambda x: (x["Posizione"], x["Data"]))[:15]:
        log(f"  {r['Posizione']}° su {r['Partenti']} · {r['Atleta']} · {r['Specialità']} · {r['Torneo']}")
    log(f"Richieste ai siti: {richieste_fatte} · errori dei siti: {len(errori_sito)}")
    for e in errori_sito[:20]:
        log(f"  ✗ {e}")
    log(f"Durata: {minuti():.1f} minuti" + (" (fermato per il limite di tempo)" if fermato else ""))


if __name__ == "__main__":
    try:
        main()
    except SystemExit as e:
        if isinstance(e.code, str):      # errore spiegato a parole: lo metto anche nel rapporto
            log(e.code)
            e.code = 1
        raise
    finally:
        (CARTELLA / "rapporto_diving.txt").write_text("\n".join(righe_rapporto) + "\n", encoding="utf-8")
        (CARTELLA / "pagine_da_controllare.txt").write_text(
            "\n".join(f"##### {url} · pagina {n}\n{testo}\n" for url, n, testo in testi_da_controllare)
            or "Nessuna pagina da controllare.\n", encoding="utf-8")
    # lancio «rosso» su GitHub se c'è qualcosa da guardare nel rapporto
    if errori_sito or any("Errore Notion" in r for r in righe_rapporto):
        sys.exit(1)
