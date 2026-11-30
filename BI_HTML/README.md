# BI em HTML — Painel de Resultados Zé&Maria

Versão web do Power BI (`PowerBI/BI_ze_maria_eletromoveis.pbip`), com as mesmas páginas, filtros e regras de cálculo, para abrir no navegador ou publicar num link com login.

## Páginas

| Página | Equivale a | O que tem |
|---|---|---|
| Resultados | Resumo Geral | 6 cards, vendas e lucro em 12 meses, cascata "para onde vai o dinheiro", desempenho por filial |
| Vendas | Vendas | Matriz que abre por grupo › categoria › produto (ou filial, na ordem que escolher) |
| Meta | Atingir Meta | Ritmo de vendas do mês por filial: meta, vendido, projeção e desvio |
| DRE | DRE Acum | DRE mês a mês, com visão Realizado / Meta / Meta mês cheio / Desvio R$ / Desvio %, abrindo por filial |
| Real × meta | DRE Mensal | DRE do período com real, meta e desvio lado a lado, abrindo por filial e por lançamento |
| Bancos | — | Extratos Itaú (OFX) e Bradesco (PDF): saldo nas contas, entradas e saídas, retiradas, empréstimos, saldo por conta e lista de movimentos. Não entra na DRE (evita contar duas vezes o que já vem do caixa) |

Filtros (valem para todas as páginas): **Ano**, **Filial** e **Mês**, com seleção múltipla. Um mês mostra só o mês; vários meses somam.

## Regras de cálculo (iguais às medidas DAX)

- **Data de referência:** último dia do período filtrado que tem venda carregada. O período é cortado nesse dia.
- **Ano anterior:** os mesmos dias do período, um ano antes.
- **Meta / desvio:** usam `financeiro.vw_orcamento_dia`. O desvio compara o real só dos meses que têm meta cadastrada (melhoria em relação ao Power BI, que comparava o período inteiro).
- **Vendas 12 meses:** sempre os 12 meses até a última venda, sem o filtro de mês.

## Como atualizar

Depois de atualizar o banco (`processa_vendas.py`, `atualizar_financeiro.py`, etc.):

```powershell
python BI_HTML\exportar_dados.py
```

Isso gera `BI_HTML\site\dados\dados.js` com os dados agregados. Para ver, abra `BI_HTML\site\index.html` no navegador (duplo clique).

> `site/dados/` tem dados da cliente: está no `.gitignore` e **nunca** vai para o GitHub.

## Estrutura

```
BI_HTML/
  exportar_dados.py    lê o PostgreSQL e gera site/dados/dados.js
  site/
    index.html         página única (navegação por #resumo, #vendas, #meta, #dre, #dremes, #bancos)
    estilo.css         visual (mesmas cores e fonte dos mockups do Power BI)
    motor.js           filtros e cálculos (equivalente às medidas DAX)
    app.js             páginas, cards, gráficos e matrizes
    lib/               ECharts e fonte Manrope (sem depender de internet)
    dados/dados.js     gerado pelo exportar_dados.py (fora do git)
```

## Publicar com login (próximo passo)

Sugestão: **Cloudflare Pages** para hospedar a pasta `site/` e **Cloudflare Access** na frente, liberando só os e-mails dos colaboradores (cada um recebe um código por e-mail para entrar). Gratuito para até 50 usuários.

1. Criar conta na Cloudflare e um projeto no Pages.
2. Publicar: `npx wrangler pages deploy BI_HTML\site --project-name painel-ze-maria`
3. Em Zero Trust › Access › Applications, proteger o endereço do Pages com a lista de e-mails autorizados.

**Não publique a pasta `site/` sem o Access configurado:** o `dados.js` tem os números da empresa.
