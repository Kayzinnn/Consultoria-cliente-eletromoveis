r"""
Carrega os extratos bancários (OFX) no banco: uma fonte que não depende da planilha de caixa.

    python atualizar_extratos.py                 # lê entrada\ofx\*.ofx (Itaú) e entrada\pdf\*.pdf (Bradesco)
    python atualizar_extratos.py C:\pasta\extratos   # .ofx e .pdf de outra pasta
    python atualizar_extratos.py --sem-banco     # só confere e gera saida\extratos\extratos.csv

- Cada arquivo substitui, naquela conta, o período que ele cobre (DTSTART a DTEND):
  exportar o mês de novo e rodar outra vez não duplica.
- Bradesco: extrato em PDF do Net Empresa (lido com pdfplumber), com "Saldo do dia" e saldo linha a linha.
- As linhas "SALDO ANTERIOR" e "SALDO TOTAL DISPONÍVEL DIA" do Itaú não são movimento:
  viram saldos (extrato_saldo) e servem para conferir a soma dia a dia.
  Se um saldo do dia não bater com a soma dos movimentos, o arquivo NÃO é gravado.
- A loja vem da conta: config\contas_bancarias.csv (banco;conta;loja;negocio;apelido).
- config\documentos_proprios.csv marca transferências entre contas do grupo (empresa)
  e retiradas para sócios (socio), pelo CPF/CNPJ que o banco informa.
"""
import csv, os, re, sys
from datetime import date, timedelta
from pathlib import Path

RAIZ = Path(__file__).resolve().parent
SAIDA = RAIZ / "saida" / "extratos"
BANCOS = {"0341": "Itaú", "341": "Itaú", "0237": "Bradesco", "237": "Bradesco"}
DOC = re.compile(r"(\d{2}\.\d{3}\.\d{3}/\d{4}-?\d{0,2}|\d{3}\.\d{3}\.\d{3}-\d{2})\s*$")


def ler_env():
    env = RAIZ / ".env"
    if env.exists():
        for l in env.read_text(encoding="utf-8").splitlines():
            if "=" in l and not l.strip().startswith("#"):
                k, v = l.split("=", 1)
                os.environ.setdefault(k.strip(), v.strip().strip('"'))


def ler_csv(p):
    with open(p, encoding="utf-8-sig") as f:
        return [r for r in csv.DictReader((l for l in f if l.strip() and not l.startswith("#")), delimiter=";")]


def ler_texto(p):
    b = p.read_bytes()
    for enc in ("utf-8", "cp1252"):
        try:
            return b.decode(enc)
        except UnicodeDecodeError:
            pass
    return b.decode("latin-1")


def tag(bloco, nome):
    m = re.search(rf"<{nome}>([^\r\n<]*)", bloco)
    return m.group(1).strip() if m else ""


def dt(s):
    return date(int(s[:4]), int(s[4:6]), int(s[6:8]))


def categoria(memo, valor):
    m = memo.upper()
    if m.startswith("PIX SAQUE"): return "Pix Saque (correspondente)"
    if m.startswith(("RENDIMENTOS", "RENTAB")): return "Rendimento de aplicação"
    if "CAPITAL GIRO" in m or "CAPITAL DE GIRO" in m: return "Parcela de empréstimo"
    if m.startswith("PAGTO ELETRON COBRANCA"): return "Boleto pago"
    if m.startswith("COMPRA DEBITO"): return "Cartão de débito"
    if m.startswith("GASTOS CARTAO DE CREDITO"): return "Fatura cartão de crédito"
    if "REDECARD" in m and valor > 0: return "Recebimento cartão (Rede)"
    if m.startswith("SISDEB REDECARD"): return "Taxa/aluguel maquininha"
    if m.startswith("PIX DEVOLVIDO"): return "Devolução de Pix" if valor > 0 else "Pix devolvido"
    if m.startswith("PIX") and "RECEBIDO" in m: return "Pix recebido"
    if m.startswith("PIX ENVIADO"): return "Pix enviado"
    if m.startswith("PIX RECEBIDO"): return "Pix recebido"
    if m.startswith("BOLETO PAGO"): return "Boleto pago"
    if m.startswith("PAGAMENTOS"): return "Pagamento (código de barras)"
    if m.startswith(("ELECTRON", "ELCSS")): return "Cartão de débito"
    if m.startswith("FATURA"): return "Fatura cartão de crédito"
    if m.startswith("RECEBIMENTOS"): return "Transferência recebida"
    if m.startswith(("TAR", "TARIFA")) or "TARIFA" in m: return "Tarifa bancária"
    return "Outros"


def contraparte(memo):
    """Nome e CPF/CNPJ da contraparte, quando o memo traz."""
    m = memo.strip()
    doc = DOC.search(m)
    documento = doc.group(1) if doc else None
    corpo = m[: doc.start()].strip() if doc else m
    corpo = re.sub(r"^PIX (QR CODE )?(RECEBIDO|DEVOLVIDO) .{0,13}?\d{2}/\d{2} ", "", corpo)
    corpo = re.sub(r"^(PIX ENVIADO|BOLETO PAGO|PAGAMENTOS|RECEBIMENTOS|RECEBIMENTO REDE \S+ \S+|FATURA ITAU EMPRESAS \S+ \S+) ?", "", corpo)
    corpo = re.sub(r"^(ELECTRON|ELCSS) ", "", corpo)
    corpo = re.sub(r"-\d{6}$", "", corpo).strip()
    rd = re.search(r"\b(?:REM|DES): (.+?)(?: \d{2}/\d{2})?$", m)   # Bradesco: REM: remetente / DES: destinatário
    if rd:
        corpo = rd.group(1).strip()
        d2 = re.match(r"(\d{2}\.\d{3}\.\d{3})\s+(.*)", corpo)
        if d2:
            documento, corpo = documento or d2.group(1), d2.group(2)
    return (corpo or None), documento


def ler_ofx(p):
    t = ler_texto(p)
    banco, conta = tag(t, "BANKID"), tag(t, "ACCTID")
    ini, fim = dt(tag(t, "DTSTART")), dt(tag(t, "DTEND"))
    led = re.search(r"<LEDGERBAL>.*?<BALAMT>([-\d.]+).*?<DTASOF>(\d{8})", t, re.S)
    movs, saldos, alertas = [], [], []
    corrente = None
    for b in re.findall(r"<STMTTRN>(.*?)</STMTTRN>", t, re.S):
        memo = re.sub(r"\s+", " ", tag(b, "MEMO") or tag(b, "NAME"))
        v = round(float(tag(b, "TRNAMT").replace(",", ".")), 2)
        d = dt(tag(b, "DTPOSTED"))
        mu = memo.upper()
        if mu.startswith("SALDO ANTERIOR"):
            saldos.append((d, "anterior", v)); corrente = v; continue
        if mu.startswith("SALDO TOTAL") or mu.startswith("SALDO DO DIA"):
            saldos.append((d, "dia", v))
            if corrente is not None and abs(corrente - v) > 0.005:
                alertas.append(f"{d:%d/%m}: soma dos movimentos dá {br(corrente)}, o banco diz {br(v)}")
            corrente = v; continue
        if not (ini <= d <= fim):
            alertas.append(f"movimento fora do período do arquivo: {d:%d/%m/%Y} {memo}")
        nome, documento = contraparte(memo)
        movs.append(dict(data=d, valor=v, tipo_ofx=tag(b, "TRNTYPE"), fitid=tag(b, "FITID") or None,
                         memo=memo, categoria=categoria(memo, v), contraparte=nome, documento=documento))
        if corrente is not None:
            corrente = round(corrente + v, 2)
    info = []
    if led:
        final = float(led.group(1))
        saldos.append((dt(led.group(2)), "final", final))
        if corrente is not None and abs(final - corrente) > 0.005:
            dif = final - corrente
            # O Itaú costuma somar no saldo final o rendimento do último dia sem listar o movimento.
            (alertas if abs(dif) >= 1 else info).append(
                f"saldo final do banco {br(final)} x calculado {br(corrente)} (diferença {br(dif)}; rendimento do último dia)")
    return dict(arquivo=p.name, banco=banco, conta=conta, ini=ini, fim=fim, movs=movs, saldos=saldos,
                alertas=alertas, info=info)


def num_br(s):
    return round(float(s.replace(".", "").replace(",", ".")), 2)


def ler_pdf_bradesco(p):
    """Extrato PDF do Bradesco Net Empresa. Dias do mais novo para o mais antigo; dentro do dia, em ordem.
    Descrição pode ocupar 3 linhas: título acima da data, detalhe (REM:/DES:) abaixo."""
    import pdfplumber
    linhas = []
    with pdfplumber.open(p) as pdf:
        texto0 = pdf.pages[0].extract_text() or ""
        for ip, pg in enumerate(pdf.pages):
            grupos = []
            for w in sorted(pg.extract_words(), key=lambda w: (w["top"], w["x0"])):
                if grupos and abs(grupos[-1]["top"] - w["top"]) <= 2:
                    grupos[-1]["ws"].append(w)
                else:
                    grupos.append({"top": w["top"], "ws": [w]})
            for g in grupos:
                linhas.append({"pag": ip, "top": g["top"], "ws": sorted(g["ws"], key=lambda w: w["x0"])})
    mc = re.search(r"Conta:\s*(\d+)\s*\|\s*([\d-]+)", texto0)
    mp = re.search(r"Período:\s*(\d{2}/\d{2}/\d{4})\s*a\s*(\d{2}/\d{2}/\d{4})", texto0)
    if not (mc and mp):
        raise ValueError(f"{p.name}: não parece um extrato do Bradesco (sem Conta/Período no cabeçalho)")
    conta = mc.group(2)
    dbr = lambda s: date(int(s[6:]), int(s[3:5]), int(s[:2]))
    ini, fim = dbr(mp.group(1)), dbr(mp.group(2))

    # só a área de lançamentos: depois do cabeçalho da tabela, antes do rodapé
    dentro, area = False, []
    for l in linhas:
        txt = " ".join(w["text"] for w in l["ws"])
        if txt.startswith("Data Descrição"):
            dentro = True; continue
        if txt.startswith("Extrato para simples conferência"):
            break
        if dentro:
            area.append(l)

    itens = []
    for l in area:
        cel = {"data": "", "desc": [], "doc": "", "tipo": "", "valor": "", "saldo": ""}
        for w in l["ws"]:
            x, t = w["x0"], w["text"]
            if x < 120 and re.fullmatch(r"\d{2}/\d{2}/\d{4}", t): cel["data"] = t
            elif x < 340: cel["desc"].append(t)
            elif x < 385: cel["doc"] += t
            elif x < 425: cel["tipo"] += t
            elif x < 480: cel["valor"] += t
            else: cel["saldo"] += t
        desc = " ".join(cel["desc"])
        if cel["data"] and desc.startswith("Saldo do dia"):
            itens.append(dict(kind="saldo", l=l, data=dbr(cel["data"]), saldo=num_br(cel["saldo"] or cel["valor"])))
        elif cel["data"] and cel["tipo"]:
            itens.append(dict(kind="mov", l=l, data=dbr(cel["data"]), desc=desc, doc=cel["doc"], tipo=cel["tipo"],
                              valor=num_br(cel["valor"]), saldo=num_br(cel["saldo"]) if cel["saldo"] else None,
                              acima=[], abaixo=[]))
        else:
            itens.append(dict(kind="texto", l=l, desc=desc))

    movs_idx = [i for i, it in enumerate(itens) if it["kind"] == "mov"]
    for i, it in enumerate(itens):
        if it["kind"] != "texto":
            continue
        ant = next((j for j in reversed(movs_idx) if j < i), None)
        prox = next((j for j in movs_idx if j > i), None)
        mesma = lambda j: j is not None and itens[j]["l"]["pag"] == it["l"]["pag"]
        # Na mesma página vale a distância (título fica ~5pt acima da data, detalhe ~5pt abaixo).
        # Do outro lado de uma quebra de página conta como 10,5pt: linha no topo da página
        # continua o lançamento anterior; título no fim da página abre o da página seguinte.
        dist_a = (it["l"]["top"] - itens[ant]["l"]["top"]) if mesma(ant) else (10.5 if ant is not None else 1e9)
        dist_p = (itens[prox]["l"]["top"] - it["l"]["top"]) if mesma(prox) else (10.5 if prox is not None else 1e9)
        alvo, lado = (ant, "abaixo") if dist_a <= dist_p else (prox, "acima")
        if alvo is not None:
            itens[alvo][lado].append(it["desc"])

    # agrupa por dia (o PDF vem do dia mais novo para o mais antigo) e confere os saldos
    dias, ordem = {}, []
    for it in itens:
        if it["kind"] == "texto":
            continue
        if it["data"] not in dias:
            dias[it["data"]] = {"movs": [], "saldo": None}; ordem.append(it["data"])
        if it["kind"] == "saldo":
            dias[it["data"]]["saldo"] = it["saldo"]
        else:
            dias[it["data"]]["movs"].append(it)
    movs, saldos, alertas = [], [], []
    anterior = None
    for d in sorted(ordem):
        seq = 0
        for it in dias[d]["movs"]:
            if anterior is None and it["saldo"] is not None:
                anterior = round(it["saldo"] - it["valor"], 2)
                saldos.append((d - timedelta(days=1), "anterior", anterior))
            esperado = round(anterior + it["valor"], 2) if anterior is not None else None
            if it["saldo"] is not None and esperado is not None and abs(esperado - it["saldo"]) > 0.005:
                alertas.append(f"{d:%d/%m}: soma dos movimentos dá {br(esperado)}, o banco diz {br(it['saldo'])}")
            anterior = it["saldo"] if it["saldo"] is not None else esperado
            seq += 1
            memo = re.sub(r"\s+", " ", " ".join(it["acima"] + [it["desc"]] + it["abaixo"])).strip()
            v = it["valor"] if it["tipo"].startswith("Créd") or it["valor"] < 0 else -abs(it["valor"])
            nome, documento = contraparte(memo)
            movs.append(dict(data=d, valor=v, tipo_ofx="CREDIT" if v >= 0 else "DEBIT", fitid=f"{d:%Y%m%d}-{seq:03d}",
                             memo=memo, categoria=categoria(memo, v), contraparte=nome, documento=documento))
        if dias[d]["saldo"] is not None:
            if anterior is not None and abs(anterior - dias[d]["saldo"]) > 0.005:
                alertas.append(f"{d:%d/%m}: soma dos movimentos dá {br(anterior)}, o banco diz {br(dias[d]['saldo'])}")
            saldos.append((d, "dia", dias[d]["saldo"]))
            anterior = dias[d]["saldo"]
    if anterior is not None:
        saldos.append((fim, "final", anterior))
    for m in movs:
        if not (ini <= m["data"] <= fim):
            alertas.append(f"movimento fora do período do arquivo: {m['data']:%d/%m/%Y} {m['memo']}")
    return dict(arquivo=p.name, banco="0237", conta=conta, ini=ini, fim=fim, movs=movs, saldos=saldos,
                alertas=alertas, info=[])


def br(x):
    return f"R$ {x:,.2f}".replace(",", "X").replace(".", ",").replace("X", ".")


def main():
    args = [a for a in sys.argv[1:] if not a.startswith("--")]
    sem_banco = "--sem-banco" in sys.argv
    pastas = [Path(args[0])] if args else [RAIZ / "entrada" / "ofx", RAIZ / "entrada" / "pdf"]
    arquivos = sorted({f for pasta in pastas if pasta.exists() for f in pasta.iterdir()
                       if f.suffix.lower() in (".ofx", ".pdf")})
    if not arquivos:
        sys.exit("Nenhum extrato (.ofx ou .pdf) em " + " e ".join(str(p) for p in pastas))

    contas = {(r["banco"].strip().zfill(4), r["conta"].strip()): r for r in ler_csv(RAIZ / "config" / "contas_bancarias.csv")}
    proprios = ler_csv(RAIZ / "config" / "documentos_proprios.csv") if (RAIZ / "config" / "documentos_proprios.csv").exists() else []

    extratos, faltando = [], []
    for p in arquivos:
        e = ler_ofx(p) if p.suffix.lower() == ".ofx" else ler_pdf_bradesco(p)
        e["banco"] = e["banco"].zfill(4)
        if (e["banco"], e["conta"]) not in contas:
            faltando.append(f"{e['banco']};{e['conta']};LOJA?;NEGOCIO?;{p.stem}")
        for m in e["movs"]:
            m["interna"] = False
            for d in proprios:
                if m["documento"] and m["documento"].startswith(d["documento"].strip()):
                    if d["tipo"].strip() == "empresa":
                        m["interna"] = True; m["categoria"] = "Transferência entre contas do grupo"
                    elif d["tipo"].strip() == "socio" and m["valor"] < 0:
                        m["categoria"] = "Retirada / Pix para sócio"
        extratos.append(e)
    if faltando:
        sys.exit("Conta(s) sem loja definida. Inclua em config\\contas_bancarias.csv:\n  " + "\n  ".join(faltando))

    erro = False
    print(f"{'Conta':<28} {'Período':<23} {'Lanç.':>5} {'Entradas':>15} {'Saídas':>15} {'Saldo final':>15}")
    for e in extratos:
        c = contas[(e["banco"], e["conta"])]
        ent = sum(m["valor"] for m in e["movs"] if m["valor"] > 0)
        sai = sum(m["valor"] for m in e["movs"] if m["valor"] < 0)
        fin = next((s for d, t, s in e["saldos"] if t == "final"), None)
        print(f"{c['apelido'][:28]:<28} {e['ini']:%d/%m/%Y} a {e['fim']:%d/%m/%Y} {len(e['movs']):>5} "
              f"{br(ent):>15} {br(sai):>15} {br(fin) if fin is not None else '-':>15}")
        for a in e["alertas"]:
            print(f"   !! {a}"); erro = erro or "soma dos movimentos" in a
        for a in e["info"]:
            print(f"   ok {a}")

    SAIDA.mkdir(parents=True, exist_ok=True)
    with open(SAIDA / "extratos.csv", "w", encoding="utf-8-sig", newline="") as f:
        w = csv.writer(f, delimiter=";")
        w.writerow(["banco", "conta", "loja", "data", "valor", "categoria", "contraparte", "documento", "interna", "memo", "arquivo"])
        for e in extratos:
            c = contas[(e["banco"], e["conta"])]
            for m in e["movs"]:
                w.writerow([BANCOS.get(e["banco"], e["banco"]), e["conta"], c["loja"], f"{m['data']:%d/%m/%Y}",
                            f"{m['valor']:.2f}".replace(".", ","), m["categoria"], m["contraparte"] or "",
                            m["documento"] or "", "sim" if m["interna"] else "", m["memo"], e["arquivo"]])
    print(f"\nConferência gravada em {(SAIDA / 'extratos.csv').relative_to(RAIZ)}")
    if erro:
        sys.exit("Algum saldo do dia não bateu com a soma dos movimentos: nada foi gravado no banco.")
    if sem_banco:
        return

    import psycopg2
    from psycopg2.extras import execute_values
    ler_env()
    conn = psycopg2.connect(host=os.environ.get("PGHOST", "localhost"), port=os.environ.get("PGPORT", "5432"),
                            dbname=os.environ.get("PGDATABASE", "ze_maria"), user=os.environ.get("PGUSER", "postgres"),
                            password=os.environ.get("PGPASSWORD"))
    with conn, conn.cursor() as cur:
        cur.execute("SELECT to_regclass('financeiro.extrato_lancamento')")
        if cur.fetchone()[0] is None:
            sys.exit("Tabelas do extrato não existem: rode python criar_banco.py antes.")
        cur.execute("SET search_path TO financeiro")
        execute_values(cur, """INSERT INTO conta_bancaria (banco, conta, loja, negocio, apelido) VALUES %s
                               ON CONFLICT (banco, conta) DO UPDATE SET loja = EXCLUDED.loja,
                               negocio = EXCLUDED.negocio, apelido = EXCLUDED.apelido""",
                       [(b, k, r["loja"].strip(), (r.get("negocio") or "").strip() or None, (r.get("apelido") or "").strip() or None)
                        for (b, k), r in contas.items()])
        total = 0
        for e in extratos:
            cur.execute("DELETE FROM extrato_lancamento WHERE banco=%s AND conta=%s AND data BETWEEN %s AND %s",
                        (e["banco"], e["conta"], e["ini"], e["fim"]))
            cur.execute("DELETE FROM extrato_saldo WHERE banco=%s AND conta=%s AND data BETWEEN %s AND %s",
                        (e["banco"], e["conta"], e["ini"] - timedelta(days=1), e["fim"]))
            if e["movs"]:
                execute_values(cur, """INSERT INTO extrato_lancamento (banco, conta, data, valor, tipo_ofx, fitid, memo,
                                       categoria, contraparte, documento, interna, arquivo) VALUES %s""",
                               [(e["banco"], e["conta"], m["data"], m["valor"], m["tipo_ofx"], m["fitid"], m["memo"],
                                 m["categoria"], m["contraparte"], m["documento"], m["interna"], e["arquivo"]) for m in e["movs"]])
            sal = {}
            for d, t, s in e["saldos"]:
                sal[(d, t)] = s
            execute_values(cur, "INSERT INTO extrato_saldo (banco, conta, data, tipo, saldo) VALUES %s",
                           [(e["banco"], e["conta"], d, t, s) for (d, t), s in sal.items()])
            total += len(e["movs"])
    conn.close()
    print(f"Banco atualizado: {total} movimentos de {len(extratos)} arquivo(s).")


if __name__ == "__main__":
    main()
