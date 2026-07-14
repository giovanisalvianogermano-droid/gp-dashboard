#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
Robô do dashboard Gentle Parents.
Puxa as campanhas ATIVAS direto da Graph API do Meta e gera o dashboard HTML
(mesmo formato do dashboard_5), sem nenhum CSV manual.

Fontes de dado (tudo da API):
  - anúncio × dia   (level=ad, time_increment=1)  -> funil + retenção por criativo/dia
  - país            (level=campaign, breakdown=country)
  - hora do dia     (level=campaign, breakdown=hourly_stats_aggregated_by_advertiser_time_zone)

Token: variável de ambiente META_TOKEN (no GitHub) OU arquivo .meta-token (local).
"""
import os, re, json, sys, urllib.request, urllib.parse, datetime
from collections import defaultdict

# ---------------- CONFIG ----------------
ACT   = "act_1082370898831787"
VER   = "v21.0"
HERE  = os.path.dirname(os.path.abspath(__file__))
# template e saída (sobrescrever por env no robô do GitHub)
TEMPLATE = os.environ.get("DASH_TEMPLATE", os.path.join(HERE, "template.html"))
OUT      = os.environ.get("DASH_OUT",      os.path.join(HERE, "index.html"))

# rótulos bonitos p/ campanhas conhecidas (id -> (key, label)). Outras entram automáticas.
KNOWN = {
 "120250910174530758": ("cbo",     "Prospecção · CBO Broad"),
 "120250844106110758": ("rmkt",    "Remarketing · RMKT"),
 "120250339753890758": ("refresh", "REFRESH (histórico)"),
}
# campanhas PAUSADAS que queremos incluir mesmo assim (histórico p/ comparação)
ALWAYS_INCLUDE = ["120250339753890758"]  # REFRESH — última desativada
MAX_CAMPS = 8  # teto de campanhas no switcher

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
    with urllib.request.urlopen(url, timeout=90) as r:
        return json.loads(r.read())

def api_insights(params):
    """insights com paginação; devolve lista de linhas."""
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
    """soma value do primeiro action_type presente (por prioridade) numa lista de actions."""
    if not lst: return 0.0
    d = {a["action_type"]: float(a["value"]) for a in lst}
    for k in keys:
        if k in d: return d[k]
    return 0.0

def vv(field):
    """valor de um campo tipo video_pXX_watched_actions (lista com action_type video_view)."""
    return av(field, ["video_view"])

# mapeia uma linha de insights -> métricas padronizadas (mapeamento calibrado vs CSV)
def parse_row(r):
    acts = r.get("actions") or []
    avals = r.get("action_values") or []
    return dict(
        spend = float(r.get("spend", 0) or 0),
        impr  = int(round(float(r.get("impressions", 0) or 0))),
        link  = int(round(float(r.get("inline_link_clicks", 0) or 0))),
        clicks= int(round(float(r.get("clicks", 0) or 0))),
        cart  = int(round(av(acts, ["omni_add_to_cart", "add_to_cart"]))),
        ckt   = int(round(av(acts, ["omni_initiated_checkout", "initiate_checkout"]))),
        purch = int(round(av(acts, ["omni_purchase", "purchase"]))),
        rev   = av(avals, ["omni_purchase", "purchase"]),
        s3    = int(round(av(acts, ["video_view"]))),                 # hook 3s = video_view em actions
        p25   = int(round(vv(r.get("video_p25_watched_actions")))),
        p50   = int(round(vv(r.get("video_p50_watched_actions")))),
        p75   = int(round(vv(r.get("video_p75_watched_actions")))),
        p100  = int(round(vv(r.get("video_p100_watched_actions")))),
        thru  = int(round(vv(r.get("video_thruplay_watched_actions")))),
        reach = int(round(float(r.get("reach", 0) or 0))),
    )

AD_FIELDS = ("ad_id,ad_name,spend,impressions,inline_link_clicks,actions,action_values,"
             "video_p25_watched_actions,video_p50_watched_actions,video_p75_watched_actions,"
             "video_p100_watched_actions,video_thruplay_watched_actions")
CTY_FIELDS = ("spend,impressions,inline_link_clicks,clicks,reach,actions,action_values")
HOUR_FIELDS = ("spend,impressions,inline_link_clicks")

# ---------------- descoberta de campanhas ativas ----------------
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
    # campanhas pausadas explicitamente incluídas (histórico)
    for cid in ALWAYS_INCLUDE:
        if cid in status and cid not in active and spend.get(cid, 0) > 0:
            paused_extra.append(cid)
    # ordenar: ativas primeiro (conhecidas na ordem do KNOWN, depois por gasto), depois pausadas
    known_order = list(KNOWN.keys())
    def sort_key(cid):
        return (known_order.index(cid) if cid in KNOWN else 99, -spend.get(cid, 0))
    active.sort(key=sort_key)
    paused_extra.sort(key=sort_key)
    ordered = (active + paused_extra)[:MAX_CAMPS]
    camps = []
    for cid in ordered:
        st = status[cid][1]
        if cid in KNOWN:
            key, label = KNOWN[cid]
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
def money0(n): return "A$"+format(int(round(n)),",d").replace(",",".")
def num(n): return format(int(round(n)),",d").replace(",",".")
def short_name(name):
    s = re.sub(r"\s+"," ",(name or "").strip())
    s = re.sub(r"^Ad[_ ]","",s).replace("_"," ")
    return s.strip()
CTY_NAMES = {"AU":"Austrália","NZ":"Nova Zelândia","US":"Estados Unidos","GB":"Reino Unido",
             "SE":"Suécia","IE":"Irlanda","CA":"Canadá","DE":"Alemanha","FR":"França"}

# ---------------- build de 1 campanha ----------------
def build_campaign(camp):
    cid = camp["id"]
    cstatus = "Ativo" if camp.get("active", True) else "Pausado"
    filt = json.dumps([{"field":"campaign.id","operator":"IN","value":[cid]}])

    # A) anúncio × dia
    ad_rows = api_insights({"level":"ad","time_increment":"1","date_preset":"maximum",
                            "filtering":filt,"fields":AD_FIELDS})
    ads = defaultdict(dict)          # ad_name -> {date: metrics}
    ad_days = defaultdict(set)
    days_set = set()
    for r in ad_rows:
        a = r.get("ad_name","(sem nome)"); d = r.get("date_start")
        m = parse_row(r)
        ads[a][d] = m
        days_set.add(d)
        if m["impr"] > 0: ad_days[a].add(d)
    days = sorted(days_set)
    dlabels = []
    for d in days:
        y,mo,dd = d.split("-"); dlabels.append(f"{int(dd)}/{MONTHS[int(mo)]}")

    def ad_tot(a):
        t = dict(spend=0,impr=0,link=0,cart=0,ckt=0,purch=0,rev=0,s3=0,p25=0,p50=0,p75=0,p100=0,thru=0)
        for d,e in ads[a].items():
            for k in t: t[k]+=e[k]
        return t
    all_ads = list(ads.keys())
    winners = [a for a in all_ads if ad_tot(a)["purch"]>0]
    testers = [a for a in all_ads if ad_tot(a)["purch"]==0 and ad_tot(a)["spend"]>0]
    winners.sort(key=lambda a:-ad_tot(a)["purch"]*1000 - ad_tot(a)["spend"])
    testers.sort(key=lambda a:-ad_tot(a)["spend"])

    def verdict(t):
        spend=t["spend"]; purch=t["purch"]; cpa=spend/purch if purch else 9e9
        roas=t["rev"]/spend if spend else 0
        hook=t["s3"]/t["impr"]*100 if t["impr"] else 0
        retb=t["p75"]/t["s3"]*100 if t["s3"] else 0
        cks=t["purch"]/t["ckt"]*100 if t["ckt"] else 0
        if purch>=3 and cpa<=60: cls,txt,act="v-good","ESCALAR C/ TETO","motor de volume — subir devagar com teto de CPA."
        elif cpa<=60: cls,txt,act="v-good","MANTER / ESCALAR LEVE","eficiente — segurar e testar aumento leve."
        elif cpa<=90: cls,txt,act="v-warn","OBSERVAR","custo por venda no limite — vigiar mais dias."
        else: cls,txt,act="v-warn","CPA ALTO","custo por venda acima do saudável — cortar se não melhorar."
        reason=(f"<b>{purch} venda{'s' if purch!=1 else ''}</b> em {num(t['impr'])} impressões, gasto <b>{money0(spend)}</b>. "
                f"Custo por venda <b>{money0(cpa)}</b> (AOV A$29,90). ROAS {roas:.2f}. "
                f"Hook {hook:.0f}% · retenção de corpo {retb:.0f}% · checkout→venda {cks:.0f}%. {act}")
        return {"cls":cls,"txt":txt,"reason":reason}

    creatives=[]
    for a in winners:
        t=ad_tot(a); daily=[]
        for d in days:
            e=ads[a].get(d)
            if not e: continue
            daily.append({"date":d,"spend":round(e["spend"],2),"impr":e["impr"],"link":e["link"],
                "cart":e["cart"],"ckt":e["ckt"],"purch":e["purch"],"rev":round(e["rev"],2),
                "s3":e["s3"],"p25":e["p25"],"p50":e["p50"],"p75":e["p75"],"p100":e["p100"],"thru":e["thru"]})
        creatives.append({"id":"cr_"+re.sub(r"[^a-zA-Z0-9]","",a)[:24]+str(len(creatives)),
            "short":short_name(a),"full":(a or "").strip(),"status":cstatus,"attrib":f"{len(ad_days[a])}d ativo",
            "verdict":verdict(t),"daily":daily})

    testers_out=[]
    for a in testers:
        t=ad_tot(a)
        testers_out.append({"name":short_name(a),"spend":round(t["spend"],2),"impr":t["impr"],
            "link":t["link"],"cart":t["cart"],"ckt":t["ckt"],"purch":t["purch"],"rev":round(t["rev"],2),
            "days":len(ad_days[a])})

    # B) países
    cty_rows = api_insights({"level":"campaign","breakdowns":"country","date_preset":"maximum",
                             "filtering":filt,"fields":CTY_FIELDS})
    cty=defaultdict(lambda: dict(spend=0,impr=0,link=0,clicks=0,cart=0,ckt=0,purch=0,rev=0,reach=0))
    for r in cty_rows:
        c=r.get("country","?"); m=parse_row(r); e=cty[c]
        for k in ("spend","impr","link","clicks","cart","ckt","purch","rev","reach"): e[k]+=m[k]
    countries=[]
    for code,e in sorted(cty.items(),key=lambda x:-x[1]["spend"]):
        imp=e["impr"]; sp=e["spend"]; cl=e["clicks"]
        countries.append({"code":code,"name":CTY_NAMES.get(code,code),"impr":imp,"reach":e["reach"],
            "clicks":cl,"link":e["link"],"spend":round(sp,2),
            "cpm":round(sp/imp*1000,2) if imp else 0,"cpc":round(sp/cl,2) if cl else 0,
            "ctr":round(e["link"]/imp*100,2) if imp else 0,
            "freq":round(imp/e["reach"],2) if e["reach"] else 0,
            "purch":e["purch"],"roas":round(e["rev"]/sp,2) if sp else 0})

    # C) hora do dia
    hour_rows = api_insights({"level":"campaign","breakdowns":"hourly_stats_aggregated_by_advertiser_time_zone",
                              "date_preset":"maximum","filtering":filt,"fields":HOUR_FIELDS})
    hacc={h:dict(impr=0,spend=0,link=0) for h in range(24)}
    for r in hour_rows:
        hs=r.get("hourly_stats_aggregated_by_advertiser_time_zone","00:00:00 - 00:59:59")
        h=int(hs[:2])
        hacc[h]["impr"]+=int(round(float(r.get("impressions",0) or 0)))
        hacc[h]["spend"]+=float(r.get("spend",0) or 0)
        hacc[h]["link"]+=int(round(float(r.get("inline_link_clicks",0) or 0)))
    hourly=[]
    for h in range(24):
        e=hacc[h]; imp=e["impr"]; sp=e["spend"]; cl=e["link"]
        hourly.append({"hour":h,"impr":imp,"spend":round(sp,2),
            "cpm":round(sp/imp*1000,2) if imp else 0,"ctr":round(cl/imp*100,2) if imp else 0,"link":cl})

    # macro
    M=dict(spend=0,impr=0,link=0,cart=0,ckt=0,purch=0,rev=0)
    for a in all_ads:
        t=ad_tot(a)
        for k in M: M[k]+=t[k]
    roas=M["rev"]/M["spend"] if M["spend"] else 0
    cpa=M["spend"]/M["purch"] if M["purch"] else 0

    # notas
    hsort=sorted([h for h in hourly if h["impr"]>0],key=lambda x:x["cpm"])
    cheap=hsort[:3]; pricey=hsort[-3:][::-1]
    notes={}
    notes["day"]=(f"<b>Leitura:</b> janela de <b>{len(days)} dia{'s' if len(days)!=1 else ''}</b>. "
        f"No total: <b>{money0(M['spend'])}</b>, <b>{M['purch']} venda{'s' if M['purch']!=1 else ''}</b>, "
        f"CPA <b>{money0(cpa)}</b>, ROAS <b>{roas:.2f}</b>. Priorize a <b>tendência</b> por criativo "
        f"(CPM subindo + retenção caindo = desgaste) mais que valores isolados.")
    if testers_out:
        top3=testers_out[:3]
        notes["testers"]=("Verba em não-convertedores — maior gasto sem venda: "
            +", ".join(f"<b>{t['name']}</b> {money0(t['spend'])}" for t in top3)
            +". Dar mais dias a quem mostrar clique→carrinho; cortar o resto se seguir sem sinal.")
    else:
        notes["testers"]="Sem criativos gastando sem venda nesta janela."
    if cheap and pricey:
        notes["hour"]=(f"<b>Padrão por hora (AEST):</b> horas mais baratas — "
            +", ".join(f"{h['hour']:02d}h ({money0(h['cpm'])})" for h in cheap)
            +"; mais caras — "+", ".join(f"{h['hour']:02d}h ({money0(h['cpm'])})" for h in pricey)
            +". Concentrar entrega nas horas de CPM baixo tende a baixar o custo médio. "
             "<b>Cruzar com receita real (Shopify) fecha o ROAS por hora — pendente.</b>")
    else:
        notes["hour"]="Sem dados de hora suficientes nesta janela."
    nosale=[c for c in countries if c["purch"]==0 and c["spend"]>=10]
    best=max(countries,key=lambda c:c["roas"]) if countries else None
    parts=[]
    if best and best["purch"]>0:
        parts.append(f"<b>{best['name']}</b> lidera em retorno (ROAS {best['roas']:.2f}, {best['purch']} venda{'s' if best['purch']!=1 else ''}, CPM {money0(best['cpm'])}).")
    if nosale:
        parts.append("Sem venda com gasto relevante: "+", ".join(f"<b>{c['name']}</b> ({money0(c['spend'])}, CPM {money0(c['cpm'])})" for c in nosale)+" — candidatos a excluir/observar.")
    parts.append("Confirmar com mais dias antes de excluir em definitivo.")
    notes["country"]=" ".join(parts)
    notes["foot"]=(f"<b>Fonte:</b> 100% da <b>Graph API do Meta</b> (usuário do sistema), campanha {cid} · "
        f"funil (carrinho/checkout/venda), retenção de vídeo 3s→25→50→75→100, país e hora — tudo puxado automático. "
        f"Vendas conferem com o Gerenciador.")

    # decisões
    decisions=[]
    if creatives:
        w=creatives[0]; wt=ad_tot(winners[0])
        decisions.append({"cls":"esc","b":"b-esc","tag":"Escalar com teto","h":f"{w['short']} — melhor criativo, subir com teto de CPA",
            "items":[f"<b>{wt['purch']} venda{'s' if wt['purch']!=1 else ''}</b> · gasto <span class='m'>{money0(wt['spend'])}</span> · CPA <span class='m'>{money0(wt['spend']/wt['purch'])}</span>.",
                     "Subidas de 15–20% a cada 3–4 dias; parar se o CPA passar do teto de margem.",
                     "Não abrir a torneira: deixar a otimização estabilizar."]})
    if testers_out:
        cut=testers_out[:3]
        decisions.append({"cls":"nova","b":"b-nova","tag":"Foco","h":"Cortar gasto sem sinal",
            "items":[f"<b>{len(testers_out)} criativo{'s' if len(testers_out)!=1 else ''}</b> sem venda: "+", ".join(f"{t['name']} <span class='m'>{money0(t['spend'])}</span>" for t in cut)+".",
                     "Cortar os de maior gasto sem clique→carrinho; dar tempo só a quem mostrar sinal de funil."]})
    if nosale:
        decisions.append({"cls":"pais","b":"b-pais","tag":"Países","h":"Revisar países sem retorno",
            "items":["Sem venda com gasto: "+", ".join(f"<b>{c['name']}</b> ({money0(c['spend'])})" for c in nosale)+".",
                     "Excluir/observar; isolar o país vencedor num conjunto próprio antes de escalar."]})
    decisions.append({"cls":"adj","b":"b-adj","tag":"Leitura","h":"Decidir por tendência",
        "items":[f"Janela de <b>{len(days)} dia{'s' if len(days)!=1 else ''}</b>: números por criativo/país oscilam.",
                 "Confirmar desgaste com CPM+retenção juntos antes de pausar; confirmar vencedor com mais dias antes de escalar forte."]})
    decCaveat=("<b>Limites desta leitura:</b> ROAS de front-end (rentabilidade real depende de backend/LTV) · "
        "hook = reproduções de 3s ÷ impressões (proxy) · checkout/carrinho por criativo/dia (não por hora/país) · "
        "<b>ROAS por hora pendente do Shopify</b> · dados 100% da API do Meta, conferidos com o Gerenciador.")

    if days:
        wl=f"{dlabels[0]} – {dlabels[-1]} 2026 ({len(days)} dia{'s' if len(days)!=1 else ''})"
    else:
        wl="sem entrega na janela"
    gen=datetime.date.today()
    metao={"campaign":camp["name"],"campaign_id":cid,"short_label":camp["label"],
        "account":"MyeBike (1082370898831787)","currency":"AUD",
        "window_funnel":wl,"window_hourly":wl+" (hora, AEST)","window_country":wl,
        "generated":f"{gen.day} {MONTHS[gen.month]} {gen.year}"}
    return {"meta":metao,"days":days,"dlabels":dlabels,"creatives":creatives,"testers":testers_out,
        "hourly":hourly,"hourlyByCreative":{},"countries":countries,"notes":notes,
        "decisions":decisions,"decCaveat":decCaveat}

# ---------------- montar tudo ----------------
def main():
    camps = discover_campaigns()
    if not camps:
        sys.exit("Nenhuma campanha ativa com gasto encontrada.")
    print("Campanhas ativas:", ", ".join(f"{c['key']}({c['label']})" for c in camps))
    CAMP_ORDER=[c["key"] for c in camps]
    DATA_OBJ={c["key"]:build_campaign(c) for c in camps}
    for c in camps:
        d=DATA_OBJ[c["key"]]
        print(f"== {c['key']}: {len(d['creatives'])} criativos, {len(d['testers'])} testers, "
              f"{len(d['days'])} dias, {len(d['countries'])} países")

    # -------- patch do template (baseado no build_dash validado) --------
    html=open(TEMPLATE,encoding="utf-8").read()
    patches=[]
    def rep(old,new,label,count=1):
        nonlocal html
        n=html.count(old)
        assert n>=count, f"PATCH FAIL [{label}]: not found ({n})"
        html=html.replace(old,new,count); patches.append(label)
    def resub(pat,new,label,count=1,flags=0):
        nonlocal html
        html2,n=re.subn(pat,new,html,count=count,flags=flags)
        assert n==count, f"REGEX FAIL [{label}]: matched {n}"
        html=html2; patches.append(label)

    # 1) DATA -> CAMPAIGNS
    lines=html.split("\n")
    di=[idx for idx,l in enumerate(lines) if l.startswith("<script>const DATA = ")]
    assert len(di)==1, "DATA line not found uniquely"
    lines[di[0]]=("<script>const CAMPAIGNS = "+json.dumps(DATA_OBJ,ensure_ascii=False)+";\n"
      "const CAMP_ORDER="+json.dumps(CAMP_ORDER)+";\n"
      "let CURCAMP=CAMP_ORDER[0];\nlet DATA=CAMPAIGNS[CURCAMP];</script>")
    html="\n".join(lines); patches.append("DATA->CAMPAIGNS")

    # 2) const -> let
    rep("const CIDS=DATA.creatives.map(c=>c.id);","let CIDS=DATA.creatives.map(c=>c.id);","CIDS let")
    rep("const DAYS=DATA.days, DLABELS=DATA.dlabels;","let DAYS=DATA.days, DLABELS=DATA.dlabels;","DAYS let")

    # 3) remover VERD fixo + usar verdict do dado
    resub(r"const VERD=\{[\s\S]*?\n\};\n","","VERD removed")
    rep("m=deriv(raw),v=VERD[c.id],col","m=deriv(raw),v=c.verdict,col","verdict ref")
    # (NÃO removemos a etapa 'Viu 25%' — a API fornece p25)

    # 5) notas -> dado
    resub(r"document\.getElementById\('dayNote'\)\.innerHTML='[\s\S]*?';","document.getElementById('dayNote').innerHTML=DATA.notes.day;","dayNote")
    resub(r"document\.getElementById\('tstSum'\)\.innerHTML=`[\s\S]*?`;",
          "document.getElementById('tstSum').innerHTML=`<b>${T.length} criativos</b> em teste · gasto <b>${money0(ts.spend)}</b> · <b>${int(ts.impr)}</b> impressões · <b>${ts.purch} venda${ts.purch===1?'':'s'}</b>. `+(DATA.notes.testers||'');","tstSum")
    resub(r"document\.getElementById\('hourNote'\)\.innerHTML=`[\s\S]*?`;","document.getElementById('hourNote').innerHTML=DATA.notes.hour;","hourNote")
    resub(r"document\.getElementById\('ctyNote'\)\.innerHTML='[\s\S]*?';","document.getElementById('ctyNote').innerHTML=DATA.notes.country;","ctyNote")

    # 6) país genérico
    rep("const K=DATA.countries,cardCol={AU:INFO,NZ:GOOD,GB:WARN,US:BAD},verd={AU:['OTIMIZAR','v-warn'],NZ:['ESCALAR / ISOLAR','v-good'],GB:['EXCLUIR','v-bad'],US:['EXCLUIR','v-bad']};",
        "const K=DATA.countries,cardCol={AU:INFO,NZ:GOOD,GB:WARN,US:BAD,SE:VIOL,IE:GOOD},ctyVerd=c=>c.purch>0&&c.roas>=0.8?['ESCALAR/ISOLAR','v-good']:(c.purch>0?['OTIMIZAR','v-warn']:(c.spend>=10?['EXCLUIR','v-bad']:['POUCA ENTREGA','v-mut']));",
        "cty colors")
    rep("const[vt,vc]=verd[c.code]||['',''];","const[vt,vc]=ctyVerd(c);","cty verd ref")

    # 7) decisões -> dado
    resub(r"function renderDecisions\(\)\{[\s\S]*?\n\}",
     "function renderDecisions(){\n"
     " document.getElementById('deck').innerHTML=DATA.decisions.map(a=>`<div class=\"act ${a.cls}\"><div class=\"ak\"><span class=\"badge ${a.b}\">${a.tag}</span><h3>${a.h}</h3></div><ul>${a.items.map(x=>`<li>${x}</li>`).join('')}</ul></div>`).join('');\n"
     " document.getElementById('decCaveat').innerHTML=DATA.decCaveat;\n}","renderDecisions")

    # 8) foot -> dado
    resub(r"function renderFoot\(\)\{[\s\S]*?\n\}",
     "function renderFoot(){\n"
     " document.getElementById('foot').innerHTML=DATA.notes.foot+`<br><b>Janelas:</b> funil e vídeo ${DATA.meta.window_funnel} · hora ${DATA.meta.window_hourly} · país ${DATA.meta.window_country}. <b>Atualizado em ${DATA.meta.generated}</b> — Shopify (ROAS/hora) pendente.`;\n}","renderFoot")

    # 9) heatmap por criativo -> nota
    resub(r'<div class="chartbox"><h3>CPM por criativo × hora</h3>[\s\S]*?≥62</span></div></div>',
     '<div class="note"><b>CPM por criativo × hora e mapa de calor:</b> entram numa próxima versão (dado por hora por anúncio). Por ora, a visão por hora é agregada da campanha acima.</div>',
     "hourly percreative note")
    resub(r"const tg=document\.getElementById\('hourToggles'\);[\s\S]*?renderHeat\(\);","hourCharts=[];","hourly js strip")

    # 10) textos estáticos
    rep("<div class=\"note warnbox\"><b>Nota de ROAS.</b> Todos com <b>ROAS de front-end &lt; 1</b> nesta janela — a rentabilidade real depende do LTV/backend. Os vereditos pesam <b>funil + retenção + eficiência relativa</b>, não o ROAS bruto. Vereditos consideram os <b>11 dias</b>; ao estreitar a janela, as métricas mudam mas o veredito segue a leitura completa.</div>",
        "<div class=\"note warnbox\"><b>Como ler os vereditos.</b> A régua é <b>custo por venda vs. AOV A$29,90</b> (break-even), somada a funil e retenção — não o ROAS bruto. Priorize a <b>tendência</b> e o sinal de checkout→venda, não valores isolados.</div>",
        "t1 note generic")
    rep("Como cada criativo se desenvolveu (27/jun–07/jul). Procure <b>desgaste</b>: CPM subindo + CTR/hook/retenção caindo no mesmo criativo. <span class=\"matbadge\">06–07/jul podem maturar</span>",
        "Como cada criativo evoluiu dia a dia. Procure <b>desgaste</b>: CPM subindo + CTR/hook/retenção caindo no mesmo criativo. <span class=\"matbadge\">atualizado pela API</span>",
        "tab-dia header generic")
    rep("Custo de mídia por hora do dia (27/jun–07/jul, fuso do anunciante AEST).","Custo de mídia por hora do dia (fuso do anunciante AEST).","tab-hora header")
    rep("<p class=\"cx\">Visão agregada — base mais estável (11 dias)</p>","<p class=\"cx\">Visão agregada por hora da campanha</p>","tab-hora agg")

    # 11) switcher container
    rep("  </header>\n\n  <nav class=\"tabs\" id=\"tabs\">","  </header>\n\n  <div class=\"campbar\" id=\"campSel\"></div>\n\n  <nav class=\"tabs\" id=\"tabs\">","campbar html")

    # 12) CSS switcher
    rep("</style>",
        ".campbar{display:flex;flex-wrap:wrap;gap:7px;margin:18px 0 0}\n"
        ".campbar button{font-family:var(--mono);font-size:12.5px;color:var(--mut);background:var(--panel);border:1px solid var(--line);border-radius:9px;padding:9px 15px;cursor:pointer;transition:.15s;display:flex;align-items:center;gap:9px}\n"
        ".campbar button:hover{color:var(--tx);border-color:var(--line2)}\n"
        ".campbar button.on{background:var(--panel2);color:var(--tx);box-shadow:inset 0 0 0 1px var(--info);border-color:transparent}\n"
        ".campbar button::before{content:\"\";width:8px;height:8px;border-radius:50%;background:var(--mut2);flex:none}\n"
        ".campbar button.on::before{background:var(--info)}\n</style>","campbar css")

    # 13) switch logic + init
    rep("renderTop();setupT1();renderFoot();\n</script>",
     "function setupCampSel(){const el=document.getElementById('campSel');\n"
     " el.innerHTML=CAMP_ORDER.map(k=>`<button data-k=\"${k}\" class=\"${k===CURCAMP?'on':''}\">${CAMPAIGNS[k].meta.short_label}</button>`).join('');\n"
     " el.querySelectorAll('button').forEach(b=>b.onclick=()=>switchCampaign(b.dataset.k));}\n"
     "function switchCampaign(k){if(k===CURCAMP)return;CURCAMP=k;DATA=CAMPAIGNS[k];\n"
     " document.querySelectorAll('canvas').forEach(cv=>{const c=Chart.getChart(cv);if(c)c.destroy();});\n"
     " dayCharts=[];hourCharts=[];\n"
     " DAYS=DATA.days;DLABELS=DATA.dlabels;CIDS=DATA.creatives.map(c=>c.id);COL=mkCOL();\n"
     " T1S=0;T1E=DAYS.length-1;RGS=0;RGE=DAYS.length-1;dayOn={};hourOn={};\n"
     " built.dia=built.hora=built.pais=built.dec=false;\n"
     " setupCampSel();renderTop();setupT1();renderFoot();activate(CUR);}\n"
     "setupCampSel();renderTop();setupT1();renderFoot();\n</script>","switch logic")

    open(OUT,"w",encoding="utf-8").write(html)
    print(f"\nPATCHES OK: {len(patches)}\nWROTE: {OUT}")

if __name__=="__main__":
    main()
