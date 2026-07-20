# Dashboard de criativos — robô

Dashboard de performance de anúncios que se atualiza **sozinho** todo dia.

## Abas

- **Visão Geral** — a conta inteira (todas as campanhas somadas): gasto, ROAS, faturamento real,
  taxa de reembolso, conversão do order bump e o funil visita → compra. Meta + Shopify.
- **Criativos** — tabela por ad set; abre em cada **criativo** (nível `ad`), e cada criativo abre
  em detalhe: funil do anúncio, **curva de retenção de vídeo** e grade de métricas com benchmark.
- **Países** — gasto × ROAS por país, para isolar/excluir mercado.

## Como funciona

1. Uma vez por dia (rotina do GitHub Actions em `.github/workflows/update.yml`), o robô roda.
2. `dashboard_bot.py` puxa as campanhas **ativas** (+ REFRESH histórico) da **Graph API do Meta**
   no nível **criativo × país × dia** + retenção de vídeo por criativo.
3. Métricas de negócio (faturamento, reembolso, order bump) vêm do **Shopify** — de `shop_snapshot.json`
   ou, quando `SHOPIFY_TOKEN` estiver configurado, direto da Admin API.
4. Ele monta o `index.html` e o **GitHub Pages** publica numa URL pública.

## Peças

- `dashboard_bot.py` — o robô (só biblioteca padrão do Python).
- `template.html` — o molde visual (Chart.js via CDN).
- `shop_snapshot.json` — números do Shopify (snapshot até o token automático entrar).
- `.github/workflows/update.yml` — rotina diária + publicação no Pages.

## Segredos (nunca no código — repo público)

- `META_TOKEN` — token de Usuário do Sistema do Meta com `ads_read`.
- `META_ACCOUNT_ID` — id da conta de anúncios (`act_...`).
- `SHOPIFY_TOKEN` + `SHOPIFY_STORE` — opcionais, para automatizar os números do Shopify.

Local: os mesmos valores podem ficar em `.meta-token` / `.meta-account` (ambos no `.gitignore`).

## Rodar na mão

Aba **Actions** → **Atualiza dashboard** → **Run workflow** (é o que o botão 🔄 do dashboard abre).
