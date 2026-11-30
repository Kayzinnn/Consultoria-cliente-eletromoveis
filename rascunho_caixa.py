r"""
Rascunho para ajudar a preencher a planilha de caixa a partir dos extratos bancários.

    python rascunho_caixa.py                      # mês dos extratos em entrada\ofx e entrada\pdf
    python rascunho_caixa.py --de 2026-11-13      # só a partir de um dia (o que ainda não foi lançado)

Gera saida\relatorios\Rascunho caixa <mês>.xlsx com:
  - Eletromóveis / Ortobom: dia a dia, as ENTRADAS por banco e loja (Pix, Rede, outros créditos)
    e os PAGAMENTOS por loja, com uma descrição sugerida no estilo da planilha e a conta sugerida
    pelas regras (config\regras_conta_caixa.csv);
  - Lançamentos: lista completa, com coluna para marcar o que já foi lançado.
Fica de fora: Pix Saque (entra e sai o mesmo valor) e rendimentos de centavos.
Transferências entre contas do grupo aparecem marcadas, para não lançar como despesa.
Não grava nada no banco de dados: lê os mesmos arquivos do atualizar_extratos.py.
"""
import csv, re, sys
from collections import defaultdict
from datetime import date
from pathlib import Path

from openpyxl import Workbook
from openpyxl.styles import Alignment, Border, Font, PatternFill, Side

import atualizar_extratos as ax

RAIZ = Path(__file__).resolve().parent
DIAS = ["SEG", "TER", "QUA", "QUI", "SEX", "SÁB", "DOM"]
MESES = ["janeiro", "fevereiro", "março", "abril", "maio", "junho", "julho", "agosto", "setembro", "outubro", "novembro", "dezembro"]
SIGLA = {"GRAÇA": "GRA", "MUCAMBO": "MUC", "ORTOBOM GRAÇA": "ORT GRA", "ORTOBOM MUCAMBO": "ORT MUC", "ORTOBOM CARNAUBAL": "ORT CARN"}
BANCO = {"0341": "ITAÚ", "0237": "BRAD"}

F = lambda **k: Font(**{"name": "Arial", "size": 10, **k})
VERDE = "3E7B4F"
CAB = PatternFill("solid", fgColor=VERDE)
DIA = PatternFill("solid", fgColor="E7F1E9")
CINZA = PatternFill("solid", fgColor="F2F3F7")
AMARELO = PatternFill("solid", fgColor="FFF8E1")
BORDA = Border(bottom=Side(style="thin", color="E6E8EF"))
MOEDA = '#,##0.00;-#,##0.00;-'


def regras():
    """Regras do caixa (regex do PostgreSQL convertida para Python: \\m e \\M viram \\b)."""
    out = []
    for r in ax.ler_csv(RAIZ / "config" / "regras_conta_caixa.csv"):
        try:
            out.append((int(r["prioridade"]), re.compile(r["padrao"].replace("\\m", r"\b").replace("\\M", r"\b"), re.I), r["conta"]))
        except (re.error, ValueError):
            pass
    return sorted(out, key=lambda x: x[0])


# Padrões que só aparecem no texto do banco (as regras do caixa usam a descrição da Veronica).
# Ficam antes das regras do caixa. Ajuste aqui ou crie a regra em config\regras_conta_caixa.csv.
REGRAS_BANCO = [
    (r"\bPOSTO\b|COMBUST", "Veículos e combustível"),
    (r"ESMALTEC|ITATIAIA|PHILCO|INDUSTRIA CEARENSE|COLCHOES", "Fornecedores de mercadoria"),
    (r"NETFLIX|SPOTIFY|KANTO", "Despesas pessoais dos sócios"),
]


def curto(nome, n=3):
    nome = re.sub(r"\b(LTDA|S/?A|S\.A\.?|ME|EPP|EIRELI|SOCIEDADE|COOPERATIVA|-)\b", "", nome or "", flags=re.I)
    return " ".join(nome.split()[:n]).upper()


def descricao(m, banco_sigla):
    c, nome, memo = m["categoria"], m["contraparte"] or "", m["memo"].upper()
    if c.startswith("Retirada"): return f"PIX {curto(nome, 1)}"
    if c.startswith("Transferência entre"): return f"TRANSF. {curto(nome)} (entre contas)"
    if c == "Parcela de empréstimo":
        p = re.search(r"PARC (\d+/\d+)", memo)
        return f"CAPITAL DE GIRO {banco_sigla}" + (f" PARC {p.group(1)}" if p else "")
    if c == "Tarifa bancária": return f"TARIFA {banco_sigla}"
    if c == "Fatura cartão de crédito": return f"CARTAO CREDITO {banco_sigla}"
    if c == "Taxa/aluguel maquininha": return "ALUGUEL MAQUININHA REDE"
    if "SEFAZ" in memo: return "DAE SEFAZ (IMPOSTO)"
    if c == "Cartão de débito": return f"DÉBITO {curto(nome.replace('COMPRA DEBITO APP VISA', ''), 3)}"
    if c == "Cheque compensado": return "CHEQUE COMPENSADO"
    if c == "Devolução de Pix": return f"ESTORNO {curto(nome)}"
    if c in ("Pix enviado", "Pix devolvido"): return f"PIX {curto(nome)}"
    if nome: return curto(nome)
    return memo[:40]


def main():
    de = next((a.split("=", 1)[1] if "=" in a else sys.argv[i + 2] for i, a in enumerate(sys.argv[1:]) if a.startswith("--de")), None)
    inicio = date.fromisoformat(de) if de else None
    contas = {(r["banco"].strip().zfill(4), r["conta"].strip()): r for r in ax.ler_csv(RAIZ / "config" / "contas_bancarias.csv")}
    proprios = ax.ler_csv(RAIZ / "config" / "documentos_proprios.csv") if (RAIZ / "config" / "documentos_proprios.csv").exists() else []
    rg = regras()

    movs = []
    for pasta in (RAIZ / "entrada" / "ofx", RAIZ / "entrada" / "pdf"):
        if not pasta.exists():
            continue
        for p in sorted(pasta.iterdir()):
            if p.suffix.lower() not in (".ofx", ".pdf"):
                continue
            e = ax.ler_ofx(p) if p.suffix.lower() == ".ofx" else ax.ler_pdf_bradesco(p)
            e["banco"] = e["banco"].zfill(4)
            c = contas.get((e["banco"], e["conta"]))
            if not c:
                sys.exit(f"Conta {e['banco']} {e['conta']} ({p.name}) sem linha em config\\contas_bancarias.csv")
            for m in e["movs"]:
                for d in proprios:
                    if m["documento"] and m["documento"].startswith(d["documento"].strip()):
                        if d["tipo"].strip() == "empresa": m["categoria"] = "Transferência entre contas do grupo"
                        elif d["tipo"].strip() == "socio" and m["valor"] < 0: m["categoria"] = "Retirada / Pix para sócio"
                if inicio and m["data"] < inicio:
                    continue
                if m["categoria"].startswith("Pix Saque") or (m["categoria"] == "Rendimento de aplicação" and abs(m["valor"]) < 5):
                    continue
                bs = BANCO.get(e["banco"], e["banco"])
                m.update(loja=c["loja"], negocio=(c.get("negocio") or "").upper(), banco=bs, sigla=SIGLA.get(c["loja"], c["loja"]))
                m["sugestao"] = descricao(m, bs)
                alvo = f"{m['sugestao']} {m['memo']}"
                m["conta"] = "" if m["valor"] > 0 or m["categoria"].startswith("Transferência") else \
                    next((cta for padrao, cta in REGRAS_BANCO if re.search(padrao, alvo, re.I)), None) or \
                    next((cta for _, rx, cta in rg if rx.search(alvo)), "A classificar")
                if m["categoria"].startswith("Retirada"): m["conta"] = "Despesas pessoais dos sócios"
                movs.append(m)
    if not movs:
        sys.exit("Nenhum movimento nos extratos (confira entrada\\ofx e entrada\\pdf).")

    mes = min(m["data"] for m in movs)
    wb = Workbook(); wb.remove(wb.active)
    for neg, titulo in (("ELETROMÓVEIS", "Eletromóveis"), ("ORTOBOM", "Ortobom")):
        ms = [m for m in movs if m["negocio"] == neg]
        if not ms:
            continue
        ws = wb.create_sheet(titulo)
        ws["A1"] = f"Rascunho do caixa — {titulo} — {MESES[mes.month - 1]}/{mes.year}"
        ws["A1"].font = F(bold=True, size=13, color=VERDE)
        ws["A2"] = "Gerado dos extratos bancários. Confira e copie para a planilha; a descrição e a conta são sugestões. Pix Saque fica de fora (entra e sai o mesmo valor)."
        ws["A2"].font = F(italic=True, color="6B7280")
        r = 4
        for d in sorted({m["data"] for m in ms}):
            dm = [m for m in ms if m["data"] == d]
            ws.cell(r, 1, f"{DIAS[d.weekday()]}  {d:%d/%m/%Y}").font = F(bold=True)
            for c in range(1, 6): ws.cell(r, c).fill = DIA
            r += 1
            ent = defaultdict(float)
            for m in dm:
                if m["valor"] > 0 and not m["categoria"].startswith(("Transferência", "Devolução")):
                    ent[f"{m['banco']} {m['sigla']}"] += m["valor"]
            for k in sorted(ent):
                ws.cell(r, 1, "Entrada").font = F(color="6B7280")
                ws.cell(r, 2, k).font = F()
                c = ws.cell(r, 4, round(ent[k], 2)); c.number_format = MOEDA; c.font = F(color="2F7D45")
                r += 1
            for m in sorted((m for m in dm if m["valor"] < 0 or m["categoria"].startswith(("Transferência", "Devolução"))), key=lambda m: (m["loja"], m["valor"])):
                ws.cell(r, 1, f"Pagamento {m['sigla']}").font = F(color="6B7280")
                ws.cell(r, 2, m["sugestao"]).font = F(bold=True)
                ws.cell(r, 3, m["conta"]).font = F(color="6B7280")
                c = ws.cell(r, 4, -m["valor"] if m["categoria"].startswith("Devolução") else abs(m["valor"])); c.number_format = MOEDA; c.font = F()
                if m["categoria"].startswith("Devolução"):
                    ws.cell(r, 3, "estorno: abate do pagamento de mesmo valor").font = F(italic=True, color="A3400E")
                ws.cell(r, 5, f"{m['banco']} · {m['memo']}").font = F(size=8, color="9CA3AF")
                if m["categoria"].startswith("Transferência"):
                    ws.cell(r, 3, "entre contas do grupo: não é despesa").font = F(italic=True, color="A3400E")
                for cc in range(1, 6): ws.cell(r, cc).border = BORDA
                r += 1
            r += 1
        for col, w in zip("ABCDE", [16, 42, 40, 14, 90]): ws.column_dimensions[col].width = w
        ws.freeze_panes = "A4"

    lan = wb.create_sheet("Lançamentos")
    cab = ["Data", "Negócio", "Loja", "Banco", "Entrada/Saída", "Valor", "Descrição sugerida", "Conta sugerida", "Categoria", "Contraparte", "CPF/CNPJ", "Texto do banco", "Já lancei?"]
    for j, t in enumerate(cab, 1):
        c = lan.cell(1, j, t); c.font = F(bold=True, color="FFFFFF"); c.fill = CAB
    for i, m in enumerate(sorted(movs, key=lambda m: (m["data"], m["negocio"], m["loja"])), 2):
        vals = [m["data"], m["negocio"].title(), m["loja"], m["banco"], "Entrada" if m["valor"] > 0 else "Saída", m["valor"],
                m["sugestao"], m["conta"], m["categoria"], m["contraparte"] or "", m["documento"] or "", m["memo"], ""]
        for j, v in enumerate(vals, 1):
            c = lan.cell(i, j, v); c.font = F(); c.border = BORDA
        lan.cell(i, 1).number_format = "dd/mm/yyyy"; lan.cell(i, 6).number_format = MOEDA
        lan.cell(i, 13).fill = AMARELO
    lan.auto_filter.ref = f"A1:M{len(movs) + 1}"
    lan.freeze_panes = "A2"
    for col, w in zip("ABCDEFGHIJKLM", [11, 13, 18, 7, 11, 12, 40, 34, 30, 30, 20, 70, 11]):
        lan.column_dimensions[col].width = w

    destino = RAIZ / "saida" / "relatorios" / f"Rascunho caixa {MESES[mes.month - 1]}-{mes.year}{' a partir de ' + inicio.strftime('%d-%m') if inicio else ''}.xlsx"
    destino.parent.mkdir(parents=True, exist_ok=True)
    wb.save(destino)
    sai = [m for m in movs if m["valor"] < 0]
    print(f"{len(movs)} movimentos ({len(sai)} pagamentos) -> {destino.relative_to(RAIZ)}")
    acl = sum(1 for m in sai if m["conta"] == "A classificar")
    if acl:
        print(f"{acl} pagamentos sem conta sugerida (aparecem como 'A classificar').")


if __name__ == "__main__":
    main()
