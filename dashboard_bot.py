#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
Robô do dashboard — v3 (criativo × país × dia + retenção de vídeo + Visão Geral).

O que mudou da v2:
  - Nível de dado passou de ad set para **criativo (level=ad)**: agora dá pra abrir
    cada ad set e analisar criativo por criativo, com curva de retenção de vídeo.
  - Nova aba **Visão Geral** que consolida TODAS as campanhas + KPIs de negócio do
    Shopify (faturamento real, taxa de reembolso, conversão do order bump).

Fontes de dado:
  - META (Graph API):
      MESTRE   -> level=ad, breakdown=country, time_increment=1  (criativo × país × dia)
      RETENÇÃO -> level=ad (total, sem breakdown)                (vídeo 3s→25→50→75→100→thru)
      STATUS   -> edge /ads (effective_status por criativo)
  - SHOPIFY (opcional): shop_snapshot.json (snapshot) OU consulta ao vivo se
      SHOPIFY_TOKEN + SHOPIFY_STORE estiverem no ambiente. Nunca quebra o build.

Segredos (nunca no código / nunca no repo público):
  META_TOKEN + META_ACCOUNT_ID  -> env (GitHub Secrets) ou arquivos .meta-token / .meta-account
"""
import os, re, json, sys, urllib.request, urllib.parse, datetime
from collections import defaultdict

VER      = "v21.0"
HERE     = os.path.dirname(os.path.abspath(__file__))
TEMPLATE = os.environ.get("DASH_TEMPLATE", os.path.join(HERE, "template.html"))
OUT      = os.environ.get("DASH_OUT",      os.path.join(HERE, "index.html"))
SHOPSNAP = os.path.join(HERE, "shop_snapshot.json")
AOV      = 29.90  # ticket médio (break-even ROAS 1.0; produto digital, COGS ~0)

# ---------------- segredos ----------------
def _secret(env, fname, label):
    v = os.environ.get(env, "").strip()
    if v: return v
    for p in (os.path.join(os.getcwd(), fname), os.path.join(HERE, fname)):
        if os.path.exists(p): return open(p).read().strip()
    sys.exit(f"ERRO: {label} não encontrado (env {env} ou arquivo {fname}).")

TOKEN = _secret("META_TOKEN", ".meta-token", "token Meta")
_acc  = _secret("META_ACCOUNT_ID", ".meta-account", "id da conta Meta")
ACT   = _acc if _acc.startswith("act_") else "act_" + _acc

KNOWN = {
 "120250910174530758": ("cbo",     "Prospecção · CBO Broad"),
 "120250844106110758": ("rmkt",    "Remarketing · RMKT"),
 "120250339753890758": ("refresh", "REFRESH (histórico)"),
}
ALWAYS_INCLUDE = ["120250339753890758"]   # REFRESH — última desativada
MAX_CAMPS = 8

# ---------------- API ----------------
def _get(url):
    with urllib.request.urlopen(url, timeout=180) as r:
        return json.loads(r.read())

def api_insights(params):
    p = dict(params); p["access_token"] = TOKEN; p["limit"] = "500"
    url = f"https://graph.facebook.com/{VER}/{ACT}/insights?" + urllib.parse.urlencode(p)
    out = []
    while url:
        resp = _get(url)
        if "error" in resp: sys.exit(f"API erro: {resp['error']}")
        out += resp.get("data", [])
        url = resp.get("paging", {}).get("next")
    return out

def api_edge(edge, params):
    p = dict(params); p["access_token"] = TOKEN; p["limit"] = "300"
    url = f"https://graph.facebook.com/{VER}/{ACT}/{edge}?" + urllib.parse.urlencode(p)
    out = []
    while url:
        resp = _get(url)
        if "error" in resp: sys.exit(f"API erro: {resp['error']}")
        out += resp.get("data", [])
        url = resp.get("paging", {}).get("next")
    return out

def av(lst, keys):
    if not lst: return 0.0
    d = {a["action_type"]: float(a["value"]) for a in lst}
    for k in keys:
        if k in d: return d[k]
    return 0.0

def vv(field): return av(field, ["video_view"])
def v1(field):
    if not field: return 0.0
    try: return float(field[0]["value"])
    except (KeyError, IndexError, ValueError): return 0.0

# ---------------- descoberta de campanhas ----------------
def discover_campaigns():
    metas = api_edge("campaigns", {"fields": "id,name,effective_status"})
    status = {c["id"]: (c.get("name",""), c.get("effective_status","")) for c in metas}
    spend_rows = api_insights({"level":"campaign","date_preset":"maximum",
                               "fields":"campaign_id,campaign_name,spend"})
    spend = {r["campaign_id"]: float(r.get("spend",0) or 0) for r in spend_rows}
    active, paused_extra = [], []
    for cid, (name, st) in status.items():
        if st == "ACTIVE" and spend.get(cid, 0) > 0:
            active.append(cid)
    for cid in ALWAYS_INCLUDE:
        if cid in status and cid not in active and spend.get(cid, 0) > 0:
            paused_extra.append(cid)
    known_order = list(KNOWN.keys())
    def sort_key(cid):
        return (known_order.index(cid) if cid in KNOWN else 99, -spend.get(cid, 0))
    active.sort(key=sort_key); paused_extra.sort(key=sort_key)
    ordered = (active + paused_extra)[:MAX_CAMPS]
    camps = []
    for cid in ordered:
        st = status[cid][1]
        if cid in KNOWN: key, label = KNOWN[cid]
        else:
            key = "c" + cid[-6:]
            label = re.sub(r"\s+", " ", status[cid][0]).strip()[:34] or key
        if st != "ACTIVE" and "hist" not in label.lower() and "pausad" not in label.lower():
            label += " · pausada"
        camps.append({"id":cid,"key":key,"label":label,
                      "name":status[cid][0],"active":st=="ACTIVE"})
    return camps

# ---------------- formatação ----------------
MONTHS = ['','jan','fev','mar','abr','mai','jun','jul','ago','set','out','nov','dez']
CTY_NAMES = {"AU":"Austrália","NZ":"Nova Zelândia","US":"Estados Unidos","GB":"Reino Unido",
             "SE":"Suécia","IE":"Irlanda","CA":"Canadá","DE":"Alemanha","FR":"França",
             "NO":"Noruega","DK":"Dinamarca","FI":"Finlândia","NL":"Holanda","unknown":"Desconhecido"}
def short_name(name):
    s = re.sub(r"\s+"," ",(name or "").strip())
    s = re.sub(r"^Ad[_ ]","",s)          # tira prefixo "Ad_" dos criativos
    s = re.sub(r"^AS\d+[_ ]","",s)        # tira prefixo "AS14_" dos ad sets
    return s.strip() or (name or "").strip()

# ---------------- build de 1 campanha ----------------
def build_campaign(camp):
    cid = camp["id"]
    cstatus = "Ativo" if camp.get("active", True) else "Pausado"
    filt = json.dumps([{"field":"campaign.id","operator":"IN","value":[cid]}])

    # status por criativo (ativo/pausado individual)
    adstat = {}
    try:
        for r in api_edge("ads", {"fields":"id,effective_status","filtering":filt}):
            adstat[r["id"]] = r.get("effective_status","")
    except Exception:
        pass

    # ---- MESTRE: criativo × país × dia ----
    MFIELDS = ("ad_id,ad_name,adset_id,adset_name,spend,impressions,inline_link_clicks,clicks,reach,"
               "actions,action_values")
    rows = api_insights({"level":"ad","breakdowns":"country","time_increment":"1",
                         "date_preset":"maximum","filtering":filt,"fields":MFIELDS})

    ad_meta   = {}   # ad_id -> {name, adset_id}
    adset_name= {}   # adset_id -> name
    days_set, cty_spend = set(), defaultdict(float)
    parsed = []
    for r in rows:
        adid = r.get("ad_id"); asid = r.get("adset_id")
        ad_meta[adid]   = {"name":short_name(r.get("ad_name","(sem nome)")), "asid":asid}
        adset_name[asid]= short_name(r.get("adset_name","(sem nome)"))
        c = r.get("country","unknown"); d = r.get("date_start")
        if not d: continue
        acts = r.get("actions") or []; avals = r.get("action_values") or []
        cell = dict(
            adid=adid, c=c, d=d,
            s=round(float(r.get("spend",0) or 0),2),
            i=int(round(float(r.get("impressions",0) or 0))),
            l=int(round(float(r.get("inline_link_clicks",0) or 0))),
            lp=int(round(av(acts,["landing_page_view","omni_landing_page_view"]))),
            k=int(round(float(r.get("clicks",0) or 0))),
            ct=int(round(av(acts,["omni_add_to_cart","add_to_cart"]))),
            co=int(round(av(acts,["omni_initiated_checkout","initiate_checkout"]))),
            p=int(round(av(acts,["omni_purchase","purchase"]))),
            r=round(av(avals,["omni_purchase","purchase"]),2),
            re=int(round(float(r.get("reach",0) or 0))),
        )
        parsed.append(cell)
        days_set.add(d); cty_spend[c]+=cell["s"]

    days = sorted(days_set)
    dlabels = []
    for d in days:
        y,mo,dd=d.split("-"); dlabels.append(f"{int(dd)}/{MONTHS[int(mo)]}")
    day_idx = {d:i for i,d in enumerate(days)}
    countries = sorted([c for c in cty_spend if c!="unknown"], key=lambda c:-cty_spend[c])
    if "unknown" in cty_spend: countries.append("unknown")

    # totais por criativo (p/ ordenar) e por ad set
    tot_ad = defaultdict(lambda: dict(s=0,p=0))
    for c in parsed:
        tot_ad[c["adid"]]["s"]+=c["s"]; tot_ad[c["adid"]]["p"]+=c["p"]
    ad_ids = [a for a in ad_meta if tot_ad[a]["s"]>0]
    # compradores primeiro, depois por gasto
    ad_ids.sort(key=lambda a:(-(tot_ad[a]["p"]>0), -(tot_ad[a]["p"]*100000 + tot_ad[a]["s"])))
    aidx = {a:i for i,a in enumerate(ad_ids)}

    # ad sets com entrega, na ordem dos criativos
    as_order = []
    for a in ad_ids:
        asid = ad_meta[a]["asid"]
        if asid not in as_order: as_order.append(asid)
    asidx = {a:i for i,a in enumerate(as_order)}

    # ---- RETENÇÃO: total por criativo (sem breakdown) ----
    RFIELDS = ("ad_id,impressions,actions,video_p25_watched_actions,video_p50_watched_actions,"
               "video_p75_watched_actions,video_p100_watched_actions,video_thruplay_watched_actions")
    ret = {}
    for r in api_insights({"level":"ad","date_preset":"maximum","filtering":filt,"fields":RFIELDS}):
        adid=r.get("ad_id")
        ret[adid]=dict(
            impr=int(round(float(r.get("impressions",0) or 0))),
            s3=int(round(av(r.get("actions"),["video_view"]))),
            p25=int(round(v1(r.get("video_p25_watched_actions")))),
            p50=int(round(v1(r.get("video_p50_watched_actions")))),
            p75=int(round(v1(r.get("video_p75_watched_actions")))),
            p100=int(round(v1(r.get("video_p100_watched_actions")))),
            thru=int(round(v1(r.get("video_thruplay_watched_actions")))),
        )

    def stat(adid):
        st = adstat.get(adid,"")
        if st == "ACTIVE": return "Ativo"
        if st: return "Pausado"
        return cstatus

    adsets = [{"id":a,"name":adset_name.get(a,"(sem nome)"),"status":cstatus} for a in as_order]
    creatives = [{"ai":asidx[ad_meta[a]["asid"]],"id":a,"name":ad_meta[a]["name"],
                  "status":stat(a),"ret":ret.get(a,{})} for a in ad_ids]

    cells = []
    for c in parsed:
        if c["adid"] not in aidx: continue
        cells.append({"a":aidx[c["adid"]],"d":day_idx[c["d"]],"c":c["c"],
            "s":c["s"],"i":c["i"],"l":c["l"],"lp":c["lp"],"k":c["k"],"ct":c["ct"],
            "co":c["co"],"p":c["p"],"r":c["r"],"re":c["re"]})

    if days:
        wl=f"{dlabels[0]} – {dlabels[-1]} 2026 ({len(days)} dia{'s' if len(days)!=1 else ''})"
    else:
        wl="sem entrega"
    gen=datetime.date.today()
    meta={"campaign":camp["name"],"campaign_id":cid,"short_label":camp["label"],
          "active":camp.get("active",True),"currency":"AUD","window":wl,
          "generated":f"{gen.day} {MONTHS[gen.month]} {gen.year}","aov":AOV}
    return {"meta":meta,"days":days,"dlabels":dlabels,"countries":countries,
            "ctyNames":{c:CTY_NAMES.get(c,c) for c in countries},
            "adsets":adsets,"creatives":creatives,"cells":cells}

# ---------------- Shopify (snapshot ou ao vivo) ----------------
def load_shop():
    snap = {}
    if os.path.exists(SHOPSNAP):
        try: snap = json.load(open(SHOPSNAP, encoding="utf-8"))
        except Exception: snap = {}
    # ao vivo é opcional; nunca pode quebrar o build
    if os.environ.get("SHOPIFY_TOKEN") and os.environ.get("SHOPIFY_STORE"):
        try:
            live = fetch_shopify_live()
            if live:
                snap["daily"]  = merge_daily(snap.get("daily", []), live)
                snap["source"] = "Shopify (Admin API) ao vivo"
                snap["updated"] = f"{datetime.date.today().day} {MONTHS[datetime.date.today().month]} {datetime.date.today().year}"
                print(f"Shopify ao vivo OK: {len(live)} dias puxados, série com {len(snap['daily'])} dias")
        except Exception as e:
            print("Shopify ao vivo falhou, usando snapshot:", e)
    return snap

def merge_daily(old, new):
    """Une a série do snapshot com a série ao vivo. O dia ao vivo SEMPRE ganha
    (reembolso pode aparecer dias depois da venda). Resultado ordenado por data."""
    by_date = {d["date"]: d for d in (old or [])}
    for d in new: by_date[d["date"]] = d
    return [by_date[k] for k in sorted(by_date)]

SHOPQL_SALES = ("FROM sales SHOW orders, gross_sales, net_sales, returns "
                "TIMESERIES day SINCE {since} UNTIL today")
SHOPQL_PROD  = ("FROM sales SHOW orders GROUP BY product_title "
                "TIMESERIES day SINCE {since} UNTIL today")

def _shopify_ql(store, token, query):
    body = json.dumps({
        "query": "query($q:String!){ shopifyqlQuery(query:$q){ __typename "
                 "... on TableResponse { tableData { rowData columns { name } } } } }",
        "variables": {"q": query},
    }).encode()
    req = urllib.request.Request(
        f"https://{store}/admin/api/2025-01/graphql.json", data=body,
        headers={"Content-Type": "application/json", "X-Shopify-Access-Token": token})
    with urllib.request.urlopen(req, timeout=120) as r:
        resp = json.loads(r.read())
    if resp.get("errors"): raise RuntimeError(resp["errors"])
    td = (resp.get("data") or {}).get("shopifyqlQuery") or {}
    return (td.get("tableData") or {}).get("rowData") or []

def fetch_shopify_live(days_back=120):
    """Puxa a série DIÁRIA de vendas + pedidos com order bump direto da Admin API.
    Só roda com SHOPIFY_TOKEN + SHOPIFY_STORE. Devolve [{date,orders,gross,net,refunds,bump_orders}]."""
    store = os.environ["SHOPIFY_STORE"].replace("https://", "").strip("/")
    token = os.environ["SHOPIFY_TOKEN"]
    bump  = (json.load(open(SHOPSNAP, encoding="utf-8")).get("bump_product")
             if os.path.exists(SHOPSNAP) else None) or "The Complete Printable Pack"
    since = (datetime.date.today() - datetime.timedelta(days=days_back)).isoformat()

    def f(x):
        try: return abs(float(x))
        except (TypeError, ValueError): return 0.0

    daily = {}
    for row in _shopify_ql(store, token, SHOPQL_SALES.format(since=since)):
        d = str(row[0])[:10]
        daily[d] = {"date": d, "orders": int(f(row[1])), "gross": round(f(row[2]), 2),
                    "net": round(f(row[3]), 2), "refunds": round(f(row[4]), 2), "bump_orders": 0}
    for row in _shopify_ql(store, token, SHOPQL_PROD.format(since=since)):
        d = str(row[0])[:10]
        if str(row[1]).strip() == bump and d in daily:
            daily[d]["bump_orders"] = int(f(row[2]))
    return [daily[k] for k in sorted(daily)]

# ---------------- montar tudo ----------------
def main():
    camps = discover_campaigns()
    if not camps: sys.exit("Nenhuma campanha ativa com gasto encontrada.")
    print("Campanhas:", ", ".join(f"{c['key']}({c['label']})" for c in camps))
    CAMP_ORDER=[c["key"] for c in camps]
    DATA_OBJ={}
    for c in camps:
        d=build_campaign(c); DATA_OBJ[c["key"]]=d
        print(f"== {c['key']}: {len(d['adsets'])} ad sets, {len(d['creatives'])} criativos, "
              f"{len(d['countries'])} países, {len(d['days'])} dias, {len(d['cells'])} células")

    SHOP = load_shop()
    gen=datetime.date.today()
    SHOP.setdefault("generated", f"{gen.day} {MONTHS[gen.month]} {gen.year}")

    html=open(TEMPLATE,encoding="utf-8").read()
    inject=("const CAMPAIGNS = "+json.dumps(DATA_OBJ,ensure_ascii=False)+";\n"
            "const CAMP_ORDER = "+json.dumps(CAMP_ORDER)+";\n"
            "const SHOP = "+json.dumps(SHOP,ensure_ascii=False)+";")
    marker="/*__DATA__*/"
    assert marker in html, "marcador /*__DATA__*/ não encontrado no template"
    html=html.replace(marker, inject)
    open(OUT,"w",encoding="utf-8").write(html)
    print(f"WROTE: {OUT}")

if __name__=="__main__":
    main()
