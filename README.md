# GP Dashboard — robô de criativos

Dashboard de criativos da Gentle Parents que se atualiza **sozinho** todo dia.

## Como funciona

1. Uma vez por dia (rotina do GitHub Actions em `.github/workflows/update.yml`), o robô roda.
2. `dashboard_bot.py` puxa as campanhas **ativas** (+ REFRESH histórico) direto da **Graph API do Meta**
   usando o token guardado no segredo `META_TOKEN`.
3. Ele monta o `index.html` (mesmo formato do dashboard, com switcher de campanha).
4. O GitHub Pages publica esse `index.html` numa URL pública.

## Peças

- `dashboard_bot.py` — o robô (só usa a biblioteca padrão do Python, sem dependências).
- `template.html` — o "molde" visual do dashboard (Chart.js).
- `.github/workflows/update.yml` — a rotina diária + publicação no Pages.

## Configuração (feita uma vez)

- Segredo `META_TOKEN`: token de Usuário do Sistema do Meta com permissão `ads_read`.
- Pages: fonte = **GitHub Actions**.

## Rodar na mão

Aba **Actions** → **Atualiza dashboard** → **Run workflow**.

## Campanhas incluídas

Ativas são detectadas automaticamente. Campanhas pausadas de histórico entram pela lista
`ALWAYS_INCLUDE` em `dashboard_bot.py` (hoje: REFRESH). Rótulos bonitos em `KNOWN`.
