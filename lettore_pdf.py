#!/usr/bin/env python3
"""Lettore dei PDF ufficiali dei risultati dei tuffi (scheda 89) · versione 0.4 (23/12/2026)
---------------------------------------------------------------------------
Omega (Mondiali, Coppa del Mondo, Europei) e i siti dei Giochi (Asiatici, Centroamericani, Sudamericani)
pubblicano PDF fatti con lo stesso modello. In fondo a ogni pagina c'è un codice, per esempio

    DIVM10MTEAM2----------PREL000100--_73D
    DIV = tuffi · M/W = genere · 3M/10M = altezza · TEAM2 = sincro · PREL/SFNL/FNL = fase · 73D = tipo

Tipi di pagina letti qui:
    73A  classifica di una fase, prova individuale        (una riga per atleta)
    73D  classifica di una fase, sincro                   (una riga più i due nomi)
    73E  dettaglio di tutti i tuffi, prova individuale    (il totale è nell'ultimo tuffo)
    73F  dettaglio di tutti i tuffi, sincro
    74   riassunto della prova, con i punti di ogni fase  (solo nei libri; è la classifica ufficiale)

Novità della 0.3, dalla prima prova a vuoto: sigle dei tuffi anche minuscole («107b»), nazione attaccata al nome
(«AleksandraPOL»), tuffi non eseguiti da chi si ritira, ritirati senza nessun tuffo («0.0 WD»), punteggio
riportato nelle semifinali della Super Final. Ogni errore dice anche QUALE classifica manca.

Novità della 0.4: un «10» dei giudici attaccato al voto prima («9.59.510 91.20 1 370.40») non viene più scambiato
per il punteggio del tuffo (Montreal 2026, finale 10 m donne).

Questo file legge soltanto il TESTO dei PDF: non scarica niente e non conosce Notion.
Se qualcosa non torna solleva PdfNonCapito: meglio una prova non scritta che una classifica sbagliata.
"""

import re
from datetime import datetime
from io import BytesIO

PUNTI = r"\d{1,3}\.\d{2}"
STATI = r"DNS|DNF|DSQ|WDR|WD"
CODICE = re.compile(r"DIV([MWX])(\d+M)(TEAM2)?-+([A-Z0-9]*?)-*\d{0,6}-*[_.]C?(73A|73D|73E|73F|74)(?![0-9A-Z])")
TUFFO = re.compile(r"(?<!\S)\d{3,4}[A-Da-d]\s+\d\.\d(?=\s|$)")   # «5337D 3.5» = numero del tuffo e difficoltà
# «10 BLAZOWSKA AleksandraPOL»: posto (anche «=10»), nome, nazione staccata oppure attaccata a una minuscola
INIZIO = r"^(?:=?(\d+)\s+)?(\S.*?)(?:\s+|(?<=[a-zà-ÿ]))([A-Z]{3})"


class PdfNonCapito(ValueError):
    """Il PDF non ha la forma attesa."""


def testo_pdf(contenuto):
    """Testo di ogni pagina di un PDF (contenuto = i byte del file)."""
    from pypdf import PdfReader
    # nei PDF di alcuni Giochi la R maiuscola esce come carattere di controllo 0x18: la rimetto a posto
    return [(p.extract_text() or "").replace("\x18", "R") for p in PdfReader(BytesIO(contenuto)).pages]


def e_cognome(parola):
    """«ZHENG», «ZSOMBOR-MURRAY» = cognome; «Jiuyuan», «A.» = nome; «di» = particella (None)."""
    if parola[0].islower():
        return None
    lettere = [c for c in parola if c.isalpha()]
    return len(lettere) > 1 and sum(c.isupper() for c in lettere) >= len(lettere) - 1 and lettere[-1].isupper()


def dividi_coppia(testo):
    """«CELAYA HERNANDEZ Juan Manuel OLVERA IBARRA Osmar» -> due nomi. Il secondo comincia dove, dopo un
    nome proprio, torna un cognome in maiuscolo."""
    parole, taglio, visto_nome = testo.split(), None, False
    for i, p in enumerate(parole):
        c = e_cognome(p)
        if c is False:
            visto_nome = True
        elif c and visto_nome:
            if taglio is not None:
                raise PdfNonCapito(f"coppia con più di due nomi: {testo}")
            taglio, visto_nome = i, False
    if taglio is None:
        raise PdfNonCapito(f"coppia non divisibile: {testo}")
    return [" ".join(parole[:taglio]), " ".join(parole[taglio:])]


def nuova(pos, nomi, noc, punti, stato):
    return {"pos": int(pos) if pos else None, "nomi": nomi, "noc": noc,
            "punti": float(punti) if punti else None, "stato": "WD" if stato == "WDR" else (stato or "")}


# ---------------------------------------------------------------------- i quattro tipi di tabella
def tabella_73a(corpo):
    """«1 WANG Zongyuan CHN 495.00  Q» oppure «NEVESCANIN Matej CRO DNS»."""
    righe = []
    for riga in corpo:
        m = re.match(rf"{INIZIO}\s+(?:({PUNTI})|({STATI})\b)(.*)$", riga)
        if m:
            pos, nome, noc, punti, stato, resto = m.groups()
            s = re.search(rf"\b({STATI})\b", resto)
            righe.append(nuova(pos, [nome], noc, punti, stato or (s and s.group(1))))
    return righe


def tabella_73d(corpo):
    """Due forme: Omega «2 MEX Q405.54 40.29CELAYA HERNANDEZ Juan Manuel» + «OLVERA IBARRA Osmar»;
    Giochi «1 WANG Zongyuan» + «ZHENG Jiuyuan» + «CHN 465.87»."""
    righe, sospeso = [], None                # sospeso = [posto, nomi] in attesa di nazione e punti
    for riga in corpo:
        m = re.match(rf"^(?:(\d+)\s+)?([A-Z]{{3}})\s+(?:[QR]\s*)?(?:({PUNTI})|({STATI})\b)\s*(?:[QR]\b)?\s*"
                     rf"(?:{PUNTI})?\s*(?:({STATI})\b)?\s*(.*)$", riga)
        if m:
            pos, noc, punti, s1, s2, nome = m.groups()
            if sospeso:                      # forma dei Giochi: i nomi erano nelle righe prima
                righe.append(nuova(sospeso[0], sospeso[1], noc, punti, s1 or s2))
                sospeso = None
            else:
                righe.append(nuova(pos, [nome] if nome else [], noc, punti, s1 or s2))
            continue
        m = re.match(r"^(\d+)\s+(\S.*)$", riga)
        if m:
            sospeso = [m.group(1), [m.group(2)]]
        elif sospeso:
            sospeso[1].append(riga)
        elif righe and len(righe[-1]["nomi"]) < 2:
            righe[-1]["nomi"].append(riga)
        else:                                # coppia senza posto (ritirata) nella forma dei Giochi
            sospeso = [None, [riga]]
    return righe


def tabella_dettaglio(corpo, coppia):
    """73E e 73F: ogni atleta ha una riga per tuffo; il punteggio è il totale progressivo dell'ultimo."""
    righe, attesa, incompleti = [], [], []
    for riga in corpo:
        if riga == "0.0":                    # tuffo mai fatto da un ritirato: non dice niente
            continue
        t = TUFFO.search(riga)
        if not t:
            m = re.match(rf"{INIZIO}\s+(?:0\.0\s+)?({STATI})\b", " ".join(attesa + [riga]))
            if m:                            # non partito: nessun tuffo
                nomi = dividi_coppia(m.group(2)) if coppia else [m.group(2)]
                righe.append(nuova(m.group(1), nomi, m.group(3), None, m.group(4)))
                attesa = []
            elif re.fullmatch(rf"({STATI})\b.*", riga) and righe and not attesa:
                righe[-1]["stato"] = re.match(STATI, riga).group(0)
            else:
                attesa.append(riga)          # pezzo di nome andato a capo
            continue
        testa = " ".join(attesa + [riga[:t.start()].strip()]).strip()
        attesa = []
        if testa:
            # nelle semifinali della Super Final dopo la nazione c'è il punteggio riportato: «CHN 255.90 1»
            m = re.match(rf"{INIZIO}(?:\s+{PUNTI}\s+=?\d+)?$", testa)
            if not m:
                raise PdfNonCapito(f"intestazione non riconosciuta: «{testa}»")
            nomi = dividi_coppia(m.group(2)) if coppia else [m.group(2)]
            if not (righe and righe[-1]["nomi"] == nomi):       # intestazione ripetuta a pagina nuova
                righe.append(nuova(m.group(1), nomi, m.group(3), None, ""))
        if not righe:
            raise PdfNonCapito(f"tuffo senza atleta: «{riga}»")
        resto = riga[t.end():]
        # punti del tuffo, posto nel turno, totale. Lo spazio dopo i punti è obbligatorio: in «9.59.510 91.20 1
        # 370.40» il pezzo «9.510 91.20» sembrerebbe punti + posto + totale, ma è il voto 10 di un giudice
        m = re.search(rf"({PUNTI})\s+=?\d+\s+({PUNTI})", resto)
        if m:                                # è un totale progressivo: vale il più alto
            righe[-1]["punti"] = max(float(m.group(2)), righe[-1]["punti"] or 0)
        s = re.search(rf"\b({STATI})\b", resto)
        if s:
            righe[-1]["stato"] = "WD" if s.group(1) == "WDR" else s.group(1)
        elif not resto.strip():              # tuffo annunciato e non eseguito
            incompleti.append(righe[-1])
        elif not m:
            raise PdfNonCapito(f"tuffo senza punteggio: «{riga}»")
    if attesa:
        raise PdfNonCapito(f"righe non capite in fondo: {attesa[:3]}")
    for x in incompleti:                     # ammesso solo per chi risulta ritirato, squalificato o non partito
        if not x["stato"]:
            raise PdfNonCapito(f"{x['nomi']}: tuffi non eseguiti, ma non è indicato il ritiro")
    return righe


def tabella_74(corpo, intestazione):
    """Riassunto: «13 DYER Collier USA 381.75 15 393.05 13». Le fasi sono scritte nell'intestazione."""
    nomi_fasi = re.findall(r"Preliminar\w*|Head-to-Head|Semi-?finals?|Finals?", intestazione, re.I)
    fasi = ["prel" if n[0] in "PpHh" else "semi" if n.lower().startswith("semi") else "fin" for n in nomi_fasi]
    if not fasi or fasi[-1] != "fin" or len(set(fasi)) != len(fasi):
        raise PdfNonCapito(f"fasi non riconosciute: «{intestazione}»")
    righe = []
    for riga in corpo:
        m = re.match(rf"^(?:(\d+)\s+)?(\S.*?)\s+([A-Z]{{3}})\s+((?:{PUNTI}|{STATI})\b.*)$", riga)
        if not m:
            raise PdfNonCapito(f"riga non capita nel riassunto: «{riga}»")
        punti = [float(x) for x in re.findall(PUNTI, m.group(4))]
        s = re.search(rf"\b({STATI})\b", m.group(4))
        if len(punti) > len(fasi):
            raise PdfNonCapito(f"troppi punteggi: «{riga}»")
        r = nuova(m.group(1), [m.group(2)], m.group(3), None, s and s.group(1))
        r["punti_fasi"] = dict(zip(fasi, punti))
        righe.append(r)
    return righe


# ---------------------------------------------------------------------- pagine e controlli
def fase_di(codice, testata):
    """Fase dal codice; se non è una delle tre note, dal titolo della pagina."""
    if codice in ("PREL", "SFNL", "FNL"):
        return {"PREL": "prel", "SFNL": "semi", "FNL": "fin"}[codice]
    t = " ".join(testata)
    if re.search(r"head.?to.?head|prelim", t, re.I):
        return "prel"
    if re.search(r"semi", t, re.I):
        return "semi"
    raise PdfNonCapito(f"fase sconosciuta: {codice}")


def leggi_pagine(pagine):
    """Restituisce (classifiche, errori).
    classifiche = {(prova, Gender, fase, tipo): {"data", "righe"}}; nel tipo 74 la fase è "".
    errori = [{"testo", "prova", "gender", "fase", "pagine"}]: le pagine non capite, con la classifica che
    contengono. Così l'agente sa che quella fase ESISTE e non scrive una prova a metà."""
    gruppi, errori = {}, []
    for n, testo in enumerate(pagine, start=1):
        m = CODICE.search(testo)
        if not m or m.group(1) == "X" or m.group(2) not in ("3M", "10M"):
            continue
        sesso, altezza, coppia, codice, tipo = m.groups()
        prova, gender = ("S" if coppia else "") + altezza, {"M": "Men", "W": "Women"}[sesso]

        def sbagliata(messaggio, fase):
            errori.append({"testo": f"pagina {n}: {messaggio}", "prova": prova, "gender": gender,
                           "fase": fase, "pagine": [n]})
        linee = [re.sub(r"\s+", " ", x).strip() for x in testo.split("\n")]
        inizio = next((i for i, x in enumerate(linee) if re.match(r"(Rank|Order)\b", x)), None)
        giorno = next((g for x in linee[:inizio] if (g := re.search(r"\b(\d{1,2}) ([A-Z]{3}) (\d{4})\b", x))), None)
        if inizio is None or giorno is None:
            fase = {"PREL": "prel", "SFNL": "semi", "FNL": "fin"}.get(codice, "riassunto" if tipo == "74" else "?")
            sbagliata(f"manca la tabella o la data ({m.group(0)})", fase)
            continue
        fine = next((i for i, x in enumerate(linee) if i > inizio
                     and (re.match(r"(Legend|Note|Official Timekeeping)", x) or CODICE.search(x))), len(linee))
        try:
            fase = "" if tipo == "74" else fase_di(codice, linee[:inizio])
        except PdfNonCapito as e:
            sbagliata(str(e), "?")
            continue
        data = datetime.strptime(" ".join(giorno.groups()).title(), "%d %b %Y").date().isoformat()
        g = gruppi.setdefault((prova, gender, fase, tipo),
                              {"data": data, "corpo": [], "testa": linee[inizio], "pagine": []})
        g["pagine"].append(n)
        g["corpo"] += [x for x in linee[inizio + 1:fine] if x and not re.fullmatch(r"Group \d+", x)]
    classifiche = {}
    for chiave, g in gruppi.items():
        prova, gender, fase, tipo = chiave
        try:
            if tipo == "73A":
                righe = tabella_73a(g["corpo"])
            elif tipo == "73D":
                righe = tabella_73d(g["corpo"])
            elif tipo == "74":
                righe = tabella_74(g["corpo"], g["testa"])
            else:
                righe = tabella_dettaglio(g["corpo"], coppia=prova.startswith("S"))
            controlla(righe, prova, fase, tipo)
            classifiche[chiave] = {"data": g["data"], "righe": righe}
        except PdfNonCapito as e:
            errori.append({"testo": f"pagina {g['pagine'][0]}, {gender} {prova} {fase or 'riassunto'} ({tipo}): {e}",
                           "prova": prova, "gender": gender, "fase": fase or "riassunto", "pagine": g["pagine"]})
    return classifiche, errori


def controlla(righe, prova, fase, tipo):
    """Controlli di coerenza sulla classifica letta."""
    if not righe:
        raise PdfNonCapito("classifica vuota")
    quanti = 2 if prova.startswith("S") else 1
    for r in righe:
        if len(r["nomi"]) != quanti or any(re.search(r"\d", n) or len(n.split()) < 2 for n in r["nomi"]):
            if tipo != "74":                                   # nel riassunto i nomi lunghi sono tagliati
                raise PdfNonCapito(f"nomi non riconosciuti: {r['nomi']} ({r['noc']})")
        if r["pos"] is None and not r["stato"]:
            raise PdfNonCapito(f"{r['nomi']} senza posto e senza stato")
        if r["pos"] is not None and tipo != "74" and r["punti"] is None:
            raise PdfNonCapito(f"{r['nomi']} senza punteggio")
    if len({(tuple(r["nomi"]), r["noc"]) for r in righe}) != len(righe):
        raise PdfNonCapito("lo stesso atleta compare due volte")
    posti = [r["pos"] for r in righe if r["pos"] is not None]
    if not posti:
        raise PdfNonCapito("nessun posto in classifica")
    if fase == "semi" and len(posti) == 6:                     # Super Final: due gruppi da 3
        return
    if posti != sorted(posti) or any(p != 1 + sum(q < p for q in posti) for p in posti):
        raise PdfNonCapito(f"posti mancanti o fuori ordine: {posti}")
    if tipo != "74":
        punti = [r["punti"] for r in righe if r["pos"] is not None]
        if punti != sorted(punti, reverse=True):
            raise PdfNonCapito("punteggi non in ordine decrescente")
