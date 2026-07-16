#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
Robô do dashboard Gentle Parents — v2 (ad set × país × dia).
Puxa as campanhas ATIVAS (+ REFRESH histórico) direto da Graph API do Meta e
gera o index.html com DUAS abas: (1) Ad sets e (2) Países, ambas com filtro de
intervalo de datas + filtro de país.

Fonte de dado (tudo da API, sem CSV):
  - MESTRE: level=adset, breakdown=country, time_increment=1  -> ad set × país × dia
  - RETENÇÃO: level=adset (total, sem breakdown)               -> vídeo 3s→25→50→75→100

Token: variável de ambiente META_TOKEN (GitHub) OU arquivo .meta-token (local).
"""
import os, re, json, sys, urllib.request, urllib.parse, datetime
from collections import defaultdict

# ---------------- CONFIG ----------------
ACT   = "act_1082370898831787"
VER   = "v21.0"
HERE  = os.path.dirname(os.path.abspath(__file__))
TEMPLATE = os.environ.get("DASH_TEMPLATE", os.path.join(HERE, "template.html"))
OUT      = os.environ.get("DASH_OUT",      os.path.join(HERE, "index.html"))
AOV      = 29.90  # ticket médio (break-even ROAS 1.0)

KNOWN = {
 "120250910174530758": ("cbo",     "Prospecção · CBO Broad"),
 "120250844106110758": ("rmkt",    "Remarketing · RMKT"),
 "120250339753890758": ("refresh", "REFRESH (histórico)"),
}
ALWAYS_INCLUDE = ["120250339753890758"]   # REFRESH — última desativada
MAX_CAMPS = 8

def get_token():
    t = os.environ.get("META_TOKEN")
    if t: return t.strip()
    for p in (os.path.join(os.getcwd(), ".meta-token"),
              "/Users/macbook/WebstormProjects/gentleparents-company/.meta-token"):
        if os.path.exists(p):
            return open(p).read().strip()
    sys.exit("ERRO: token não encontrado (env META_TOKEN ou arquivo .meta-token).")

TOKEN = get_token()

# ---------------- API ----------------
def _get(url):
    with urllib.request.urlopen(url, timeout=120) as r:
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
    p = dict(params); p["access_token"] = TOKEN; p["limit"] = "200"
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

# ---------------- descoberta de campanhas ----------------
def discover_campaigns():
    metas = api_edge("campaigns", {"fields": "id,name,effective_status"})
    status = {c["id"]: (c.get("name",""), c.get("effective_status","")) for c in metas}
    spend_rows = api_insights({"level": "campaign", "date_preset": "maximum",
                               "fields": "campaign_id,campaign_name,spend"})
    spend = {r["campaign_id"]: float(r.get("spend", 0) or 0) for r in spend_rows}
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
        camps.append({"id": cid, "key": key, "label": label,
                      "name": status[cid][0], "active": st == "ACTIVE"})
    return camps

# ---------------- formatação ----------------
MONTHS = ['','jan','fev','mar','abr','mai','jun','jul','ago','set','out','nov','dez']
CTY_NAMES = {"AU":"Austrália","NZ":"Nova Zelândia","US":"Estados Unidos","GB":"Reino Unido",
             "SE":"Suécia","IE":"Irlanda","CA":"Canadá","DE":"Alemanha","FR":"França",
             "unknown":"Desconhecido"}
def short_name(name):
    s = re.sub(r"\s+"," ",(name or "").strip())
    s = re.sub(r"^Ad[_ ]","",s)
    return s.strip()

# ---------------- build de 1 campanha ----------------
def build_campaign(camp):
    cid = camp["id"]
    cstatus = "Ativo" if camp.get("active", True) else "Pausado"
    filt = json.dumps([{"field":"campaign.id","operator":"IN","value":[cid]}])

    # ---- MESTRE: ad set × país × dia ----
    MFIELDS = ("adset_id,adset_name,spend,impressions,inline_link_clicks,clicks,reach,"
               "actions,action_values")
    rows = api_insights({"level":"adset","breakdowns":"country","time_increment":"1",
                         "date_preset":"maximum","filtering":filt,"fields":MFIELDS})

    adset_meta = {}          # id -> name
    days_set, cty_spend = set(), defaultdict(float)
    parsed = []
    for r in rows:
        aid = r.get("adset_id"); an = short_name(r.get("adset_name","(sem nome)"))
        adset_meta[aid] = an
        c = r.get("country","unknown"); d = r.get("date_start")
        acts = r.get("actions") or []; avals = r.get("action_values") or []
        cell = dict(
            aid=aid, c=c, d=d,
            s=round(float(r.get("spend",0) or 0),2),
            i=int(round(float(r.get("impressions",0) or 0))),
            l=int(round(float(r.get("inline_link_clicks",0) or 0))),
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
    # países ordenados por gasto (unknown por último)
    countries = sorted([c for c in cty_spend if c!="unknown"], key=lambda c:-cty_spend[c])
    if "unknown" in cty_spend: countries.append("unknown")

    # totais por ad set (p/ ordenar + status de comprador)
    tot = defaultdict(lambda: dict(s=0,p=0))
    for c in parsed:
        tot[c["aid"]]["s"]+=c["s"]; tot[c["aid"]]["p"]+=c["p"]
    adset_ids = list(adset_meta.keys())
    # só ad sets com entrega; compradores primeiro, depois por gasto
    adset_ids = [a for a in adset_ids if tot[a]["s"]>0]
    adset_ids.sort(key=lambda a:(-(tot[a]["p"]>0), -tot[a]["p"]*1000 - tot[a]["s"]))
    aidx = {a:i for i,a in enumerate(adset_ids)}

    # ---- RETENÇÃO: total por ad set (sem breakdown) ----
    RFIELDS = ("adset_id,impressions,actions,video_p25_watched_actions,video_p50_watched_actions,"
               "video_p75_watched_actions,video_p100_watched_actions,video_thruplay_watched_actions")
    rret = api_insights({"level":"adset","date_preset":"maximum","filtering":filt,"fields":RFIELDS})
    ret = {}
    for r in rret:
        aid=r.get("adset_id")
        ret[aid]=dict(
            impr=int(round(float(r.get("impressions",0) or 0))),
            s3=int(round(av(r.get("actions"),["video_view"]))),
            p25=int(round(vv(r.get("video_p25_watched_actions")))),
            p50=int(round(vv(r.get("video_p50_watched_actions")))),
            p75=int(round(vv(r.get("video_p75_watched_actions")))),
            p100=int(round(vv(r.get("video_p100_watched_actions")))),
            thru=int(round(vv(r.get("video_thruplay_watched_actions")))),
        )

    adsets = []
    for a in adset_ids:
        adsets.append({"id":a,"name":adset_meta[a],"status":cstatus,
                       "buyer":tot[a]["p"]>0,"ret":ret.get(a,{})})

    # células compactas (só as com ad set válido)
    cells = []
    for c in parsed:
        if c["aid"] not in aidx: continue
        cells.append({"a":aidx[c["aid"]],"d":day_idx[c["d"]],"c":c["c"],
            "s":c["s"],"i":c["i"],"l":c["l"],"k":c["k"],"ct":c["ct"],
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
            "adsets":adsets,"cells":cells}

# ---------------- montar tudo ----------------
def main():
    camps = discover_campaigns()
    if not camps: sys.exit("Nenhuma campanha ativa com gasto encontrada.")
    print("Campanhas:", ", ".join(f"{c['key']}({c['label']})" for c in camps))
    CAMP_ORDER=[c["key"] for c in camps]
    DATA_OBJ={}
    for c in camps:
        d=build_campaign(c); DATA_OBJ[c["key"]]=d
        print(f"== {c['key']}: {len(d['adsets'])} ad sets, {len(d['countries'])} países, "
              f"{len(d['days'])} dias, {len(d['cells'])} células")

    html=open(TEMPLATE,encoding="utf-8").read()
    inject=("const CAMPAIGNS = "+json.dumps(DATA_OBJ,ensure_ascii=False)+";\n"
            "const CAMP_ORDER = "+json.dumps(CAMP_ORDER)+";")
    marker="/*__DATA__*/"
    assert marker in html, "marcador /*__DATA__*/ não encontrado no template"
    html=html.replace(marker, inject)
    open(OUT,"w",encoding="utf-8").write(html)
    print(f"WROTE: {OUT}")

if __name__=="__main__":
    main()
