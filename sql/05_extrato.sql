-- =============================================================================
-- Zé&Maria — Extratos bancários (OFX) — fonte independente da planilha de caixa
--   conta_bancaria      de-para conta do banco -> loja (config/contas_bancarias.csv)
--   extrato_lancamento  um registro por movimento do extrato (sem as linhas de saldo)
--   extrato_saldo       saldo anterior, saldo do dia e saldo final informados pelo banco
-- Carga: python atualizar_extratos.py   (cada arquivo substitui o período dele naquela conta)
-- =============================================================================
SET search_path TO financeiro;

CREATE TABLE IF NOT EXISTS conta_bancaria (
    banco    text NOT NULL,          -- código do banco (0341 = Itaú, 0237 = Bradesco)
    conta    text NOT NULL,          -- ACCTID do OFX
    loja     text NOT NULL,
    negocio  text,
    apelido  text,
    PRIMARY KEY (banco, conta)
);

CREATE TABLE IF NOT EXISTS extrato_lancamento (
    id           bigserial PRIMARY KEY,
    banco        text NOT NULL,
    conta        text NOT NULL,
    data         date NOT NULL,
    valor        numeric(14,2) NOT NULL,      -- entrada +, saída -
    tipo_ofx     text,
    fitid        text,
    memo         text NOT NULL,
    categoria    text NOT NULL,               -- Pix recebido, Boleto pago, Recebimento cartão (Rede)...
    contraparte  text,
    documento    text,                        -- CPF/CNPJ da contraparte, quando o banco informa
    interna      boolean NOT NULL DEFAULT false,  -- transferência entre contas do próprio grupo
    arquivo      text,
    carregado_em timestamptz NOT NULL DEFAULT now(),
    UNIQUE (banco, conta, fitid)
);
CREATE INDEX IF NOT EXISTS extrato_lancamento_conta_data ON extrato_lancamento (banco, conta, data);

CREATE TABLE IF NOT EXISTS extrato_saldo (
    banco  text NOT NULL,
    conta  text NOT NULL,
    data   date NOT NULL,
    tipo   text NOT NULL CHECK (tipo IN ('anterior', 'dia', 'final')),
    saldo  numeric(14,2) NOT NULL,
    PRIMARY KEY (banco, conta, data, tipo)
);

-- Visão para análise e conciliação: loja da conta + sugestão de conta gerencial pelas mesmas
-- regras do caixa (config/regras_conta_caixa.csv). A sugestão é só para saídas não internas.
CREATE OR REPLACE VIEW vw_extrato AS
SELECT e.id, e.banco, CASE e.banco WHEN '0341' THEN 'Itaú' WHEN '0237' THEN 'Bradesco' ELSE e.banco END AS banco_nome,
       e.conta, c.apelido, c.loja, c.negocio, e.data, e.valor,
       CASE WHEN e.valor >= 0 THEN 'Entrada' ELSE 'Saída' END AS sentido,
       e.categoria, e.contraparte, e.documento, e.interna, e.memo,
       r.conta AS conta_sugerida, r.grupo_dre AS grupo_dre_sugerido, r.entra_no_dre AS entra_no_dre_sugerido,
       e.arquivo, e.carregado_em
FROM extrato_lancamento e
JOIN conta_bancaria c USING (banco, conta)
LEFT JOIN LATERAL (
    SELECT rc.conta, rc.grupo_dre, rc.entra_no_dre
    FROM regra_conta rc
    WHERE e.valor < 0 AND NOT e.interna AND e.memo ~* rc.padrao
    ORDER BY rc.prioridade
    LIMIT 1
) r ON true;

COMMENT ON VIEW vw_extrato IS 'Movimentos dos extratos OFX com loja e sugestão de classificação (regras do caixa).';
