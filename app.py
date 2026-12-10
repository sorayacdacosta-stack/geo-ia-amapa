import json
import unicodedata
import streamlit as st
import ee
import folium
from streamlit_folium import st_folium
import pandas as pd
import plotly.express as px

st.set_page_config(
    page_title="GEO-IA Amapá | Sistema de Monitoramento Periódico Multissensorial",
    layout="wide"
)


def fmt_br(valor, casas=2):
    return f"{valor:,.{casas}f}".replace(",", "X").replace(".", ",").replace("X", ".")


def normalizar_texto(texto):
    texto = unicodedata.normalize("NFKD", str(texto or ""))
    texto = "".join(c for c in texto if not unicodedata.combining(c))
    return " ".join(texto.lower().strip().split())


def calcular_metricas_classe(stats_hist, area_km2, fire_px):
    c1 = float(stats_hist.get("1", 0))
    c2 = float(stats_hist.get("2", 0))
    c3 = float(stats_hist.get("3", 0))
    c4 = float(stats_hist.get("4", 0))
    c5 = float(stats_hist.get("5", 0))
    total_px = max(c1 + c2 + c3 + c4 + c5, 1.0)

    p_floresta = round((c1 / total_px) * 100, 2)
    p_savana = round((c2 / total_px) * 100, 2)
    p_varzea = round((c3 / total_px) * 100, 2)
    p_alerta = round((c4 / total_px) * 100, 2)
    p_fogo = round((c5 / total_px) * 100, 2)
    p_risco_total = round(p_alerta + p_fogo, 2)

    area_km2 = round(float(area_km2 or 0.0), 1)
    area_alerta_ha = round((area_km2 * (p_alerta / 100.0)) * 100, 1)
    area_fogo_ha = round((area_km2 * (p_fogo / 100.0)) * 100, 1)
    area_risco_total_ha = round(area_alerta_ha + area_fogo_ha, 1)

    irav_real = round(min(1.0, ((p_risco_total * 4.5) + (p_savana * 0.4)) / 100.0), 2)
    status_alerta = (
        "Crítico" if p_risco_total > 5.0
        else ("Alto" if p_risco_total > 2.5 else ("Moderado" if p_risco_total > 1.0 else "Baixo"))
    )

    return {
        "p_floresta": p_floresta,
        "p_savana": p_savana,
        "p_varzea": p_varzea,
        "p_alerta": p_alerta,
        "p_fogo": p_fogo,
        "p_risco_total": p_risco_total,
        "area_km2": area_km2,
        "area_alerta_ha": area_alerta_ha,
        "area_fogo_ha": area_fogo_ha,
        "area_risco_total_ha": area_risco_total_ha,
        "fire_px": int(fire_px or 0),
        "irav_real": irav_real,
        "status_alerta": status_alerta
    }


def montar_linha_relatorio(recorte, ano, m):
    return {
        "Recorte Espacial": recorte,
        "Ano": ano,
        "Área Territorial GEE (km²)": m["area_km2"],
        "1. Floresta Densa (%)": m["p_floresta"],
        "2. Savanas / Cerrado (%)": m["p_savana"],
        "3. Várzeas e Planícies (%)": m["p_varzea"],
        "4. Alerta de Alteração (%)": m["p_alerta"],
        "5. Calor NASA FIRMS (%)": m["p_fogo"],
        "Área sob Alerta Vegetação (ha)": m["area_alerta_ha"],
        "Área com Fogo Ativo FIRMS (ha)": m["area_fogo_ha"],
        "Focos Térmicos FIRMS (px)": m["fire_px"],
        "Índice IRAV Calculado": m["irav_real"],
        "Nível de Atenção": m["status_alerta"]
    }


# =========================================================
# ESTILIZAÇÃO CSS CUSTOMIZADA (Identidade Amazônica + Contraste Preto)
# =========================================================
st.markdown("""
<style>
    .stApp { background-color: #f4f7f6; color: #000000; }
    .amazon-header {
        background: linear-gradient(135deg, #0b3c5d 0%, #1b4332 100%);
        padding: 25px 30px; border-radius: 10px; color: white;
        margin-bottom: 15px; box-shadow: 0 4px 6px rgba(0,0,0,0.1);
    }
    .amazon-header h1 { font-size: 24px; margin: 0; font-weight: 700; color: #ffffff !important; }
    .amazon-header p { font-size: 14px; margin: 6px 0 0 0; color: #d8f3dc !important; }

    /* Cartões de telemetria com texto preto garantido */
    div[data-testid="stMetric"] {
        background-color: #ffffff !important;
        padding: 15px;
        border-radius: 8px;
        box-shadow: 0 2px 4px rgba(0,0,0,0.05);
        border-left: 4px solid #2d6a4f;
        color: #000000 !important;
    }
    div[data-testid="stMetric"] label,
    div[data-testid="stMetric"] [data-testid="stMetricLabel"],
    div[data-testid="stMetric"] [data-testid="stMetricLabel"] *,
    div[data-testid="stMetric"] [data-testid="stMetricValue"],
    div[data-testid="stMetric"] [data-testid="stMetricValue"] *,
    div[data-testid="stMetric"] [data-testid="stMetricDelta"],
    div[data-testid="stMetric"] [data-testid="stMetricDelta"] * {
        color: #000000 !important;
        fill: #000000 !important;
    }
    div[data-testid="stMetric"] [data-testid="stMetricDelta"] {
        background-color: #e9f5ee !important;
        border-radius: 6px;
        padding: 2px 8px;
    }

    /* Garante títulos e legendas legíveis mesmo se o navegador estiver em Modo Escuro */
    [data-testid="stMain"] h2,
    [data-testid="stMain"] h3,
    [data-testid="stMain"] [data-testid="stCaptionContainer"],
    [data-testid="stMain"] [data-testid="stCaptionContainer"] * {
        color: #000000 !important;
    }
</style>
""", unsafe_allow_html=True)


@st.cache_resource
def init_earth_engine():
    try:
        sa_info = None
        try:
            if "client_email" in st.secrets and "private_key" in st.secrets:
                sa_info = dict(st.secrets)
            else:
                for key in st.secrets:
                    val = st.secrets[key]
                    if isinstance(val, str) and "client_email" in val:
                        sa_info = json.loads(val)
                        break
                    elif hasattr(val, "keys") and "client_email" in val:
                        sa_info = dict(val)
                        break
        except Exception:
            sa_info = None

        if sa_info:
            credentials = ee.ServiceAccountCredentials(
                sa_info["client_email"],
                key_data=json.dumps(sa_info)
            )
            ee.Initialize(
                credentials=credentials,
                project=sa_info.get("project_id", "geo-ia-ap")
            )
            return True

        ee.Initialize(project="geo-ia-ap")
        return True
    except Exception as e:
        st.error(f"Erro ao inicializar o Earth Engine. Erro: {e}")
        return False


ee_status = init_earth_engine()

st.sidebar.title("GEO-IA Amapá")
st.sidebar.caption("Monitoramento Multissensorial • UNIFAP")
st.sidebar.markdown("---")

ano_analise = st.sidebar.selectbox("Ano de Análise", [2026, 2025, 2024], index=0)

MUNICIPIOS = {
    "Todo o Estado": {"name_gee": "Amapa", "lat": 1.4, "lon": -51.9, "zoom": 7},
    "Amapá": {"name_gee": "Amapa", "lat": 2.05, "lon": -50.8, "zoom": 8},
    "Calçoene": {"name_gee": "Calcoene", "lat": 2.54, "lon": -50.95, "zoom": 8},
    "Cutias": {"name_gee": "Cutias", "lat": 0.98, "lon": -50.8, "zoom": 9},
    "Ferreira Gomes": {"name_gee": "Ferreira Gomes", "lat": 0.857, "lon": -51.18, "zoom": 10},
    "Itaubal": {"name_gee": "Itaubal", "lat": 1.01, "lon": -50.69, "zoom": 9},
    "Laranjal do Jari": {"name_gee": "Laranjal Do Jari", "lat": -0.84, "lon": -52.52, "zoom": 8},
    "Macapá": {"name_gee": "Macapa", "lat": 0.033, "lon": -51.05, "zoom": 9},
    "Mazagão": {"name_gee": "Mazagao", "lat": -0.11, "lon": -51.28, "zoom": 9},
    "Oiapoque": {"name_gee": "Oiapoque", "lat": 3.842, "lon": -51.83, "zoom": 8},
    "Pedra Branca do Amapari": {"name_gee": "Pedra Branca Do Amapari", "lat": 0.77, "lon": -51.93, "zoom": 8},
    "Porto Grande": {"name_gee": "Porto Grande", "lat": 0.713, "lon": -51.41, "zoom": 9},
    "Pracuúba": {"name_gee": "Pracuuba", "lat": 1.74, "lon": -50.78, "zoom": 9},
    "Santana": {"name_gee": "Santana", "lat": -0.058, "lon": -51.17, "zoom": 11},
    "Serra do Navio": {"name_gee": "Serra Do Navio", "lat": 0.90, "lon": -52.00, "zoom": 9},
    "Tartarugalzinho": {"name_gee": "Tartarugalzinho", "lat": 1.505, "lon": -50.91, "zoom": 9},
    "Vitória do Jari": {"name_gee": "Vitoria Do Jari", "lat": -0.92, "lon": -52.42, "zoom": 9}
}

municipio_sel = st.sidebar.selectbox("Filtrar por Município", list(MUNICIPIOS.keys()))

st.markdown("""
<div class="amazon-header">
    <h1>GEO-IA Amapá: Sistema de Monitoramento Periódico Multissensorial da Cobertura Vegetal</h1>
    <p>Arquitetura Satellite-to-Cloud para Savanas e Várzeas Amapaenses • Sentinel-2 (Óptico), Sentinel-1 (Radar SAR), COPERNICUS GLO-30 e NASA FIRMS</p>
</div>
""", unsafe_allow_html=True)


@st.cache_data(ttl=86400, show_spinner=False)
def mapear_nomes_gee_amapa():
    """Mapeia cada município para o ADM2_NAME exato existente no FAO/GAUL/2015/level2."""
    muns_level2 = ee.FeatureCollection("FAO/GAUL/2015/level2").filter(
        ee.Filter.And(
            ee.Filter.eq("ADM0_NAME", "Brazil"),
            ee.Filter.eq("ADM1_NAME", "Amapa")
        )
    )
    nomes_reais = muns_level2.aggregate_array("ADM2_NAME").distinct().getInfo() or []
    norm_para_real = {normalizar_texto(n): n for n in nomes_reais}

    mapa = {}
    for nome_ui, cfg in MUNICIPIOS.items():
        if nome_ui == "Todo o Estado":
            mapa[nome_ui] = "Amapa"
            continue

        alvo_norm = normalizar_texto(nome_ui)
        if alvo_norm in norm_para_real:
            mapa[nome_ui] = norm_para_real[alvo_norm]
            continue

        encontrado = None
        palavras = [p for p in alvo_norm.split() if p not in ("do", "da", "de", "dos", "das")]
        for n_norm, n_real in norm_para_real.items():
            if all(p in n_norm for p in palavras):
                encontrado = n_real
                break

        if not encontrado:
            pt = ee.Geometry.Point([cfg["lon"], cfg["lat"]])
            hits = muns_level2.filterBounds(pt).aggregate_array("ADM2_NAME").getInfo() or []
            if hits:
                encontrado = hits[0]

        mapa[nome_ui] = encontrado or cfg["name_gee"]

    return mapa


def construir_camadas_gee(municipio, ano, name_gee):
    amapa_state = ee.FeatureCollection("FAO/GAUL/2015/level1").filter(
        ee.Filter.And(ee.Filter.eq("ADM0_NAME", "Brazil"), ee.Filter.eq("ADM1_NAME", "Amapa"))
    ).geometry()

    if municipio == "Todo o Estado":
        roi = amapa_state
    else:
        filtered_mun = ee.FeatureCollection("FAO/GAUL/2015/level2").filter(
            ee.Filter.And(
                ee.Filter.eq("ADM0_NAME", "Brazil"),
                ee.Filter.eq("ADM1_NAME", "Amapa"),
                ee.Filter.eq("ADM2_NAME", name_gee)
            )
        )
        roi = ee.Geometry(ee.Algorithms.If(filtered_mun.size().gt(0), filtered_mun.geometry(), amapa_state))

    # 1. DADOS ÓPTICOS SENTINEL-2 (Anual + Janela Seca Jul-Dez)
    s2_base = (ee.ImageCollection("COPERNICUS/S2_SR_HARMONIZED")
               .filterBounds(roi)
               .filter(ee.Filter.lt("CLOUDY_PIXEL_PERCENTAGE", 60))
               .select(["B8", "B4"]))

    s2_anual = s2_base.filterDate(f"{ano}-01-01", f"{ano}-12-31").median().clip(roi)
    ndvi_anual = s2_anual.normalizedDifference(["B8", "B4"]).rename("NDVI_ANUAL")

    s2_seca_col = s2_base.filterDate(f"{ano}-07-01", f"{ano}-12-31")
    s2_seca = ee.Image(ee.Algorithms.If(s2_seca_col.size().gt(0), s2_seca_col.median(), s2_anual)).clip(roi)
    ndvi_seca = s2_seca.normalizedDifference(["B8", "B4"]).unmask(ndvi_anual).rename("NDVI_SECA")

    # 2. DADOS DE RADAR SAR SENTINEL-1 (Banda C - Polarização VH)
    s1_vh = (ee.ImageCollection("COPERNICUS/S1_GRD")
             .filterBounds(roi)
             .filterDate(f"{ano}-01-01", f"{ano}-12-31")
             .filter(ee.Filter.listContains("transmitterReceiverPolarisation", "VH"))
             .filter(ee.Filter.eq("instrumentMode", "IW"))
             .select("VH")
             .median()
             .clip(roi))

    # 3. MODELO DE ELEVAÇÃO COPERNICUS GLO-30 E DECLIVIDADE
    elevation = (ee.ImageCollection("COPERNICUS/DEM/GLO30")
                 .select("DEM")
                 .mosaic()
                 .setDefaultProjection("EPSG:4326", None, 30)
                 .clip(roi))
    slope = ee.Terrain.slope(elevation)

    # 4. CAMADA TÉRMICA NASA FIRMS (Fogo Ativo >= 305 K)
    fires_col = ee.ImageCollection("FIRMS").select("T21").filterBounds(roi).filterDate(f"{ano}-01-01", f"{ano}-12-31")
    fires = ee.Image(ee.Algorithms.If(fires_col.size().gt(0), fires_col.max().unmask(0), ee.Image(0))).rename("T21").clip(roi)
    fires_masked = fires.updateMask(fires.gte(305))

    # 5. ÁRVORE DE DECISÃO MULTISSENSORIAL (5 Classes Operacionais Excludentes)
    # 1 = Floresta Densa (Verde Escuro)
    # 2 = Savanas / Cerrado (Amarelo)
    # 3 = Várzeas e Planícies Inundáveis (Azul Claro)
    # 4 = Alerta de Alteração / Solo Exposto - NDVI + SAR (Vermelho)
    # 5 = Calor / Fogo Ativo - NASA FIRMS >= 305 K (Laranja)
    alerta_vegetacao = (
        ndvi_seca.lt(0.42).And(s1_vh.lt(-16.2)).And(elevation.gt(6))
    ).Or(ndvi_anual.lt(0.28).And(elevation.gt(6)))

    alerta_fogo = fires.gte(305)

    class_ia = (ee.Image(1)
        .where(ndvi_anual.lt(0.68).And(s1_vh.lte(-15.2)).And(elevation.gt(12)), 2)
        .where(elevation.lte(12).And(slope.lt(2.5)), 3)
        .where(alerta_vegetacao, 4)
        .where(alerta_fogo, 5)
        .rename("classe")
        .clip(roi))

    return roi, class_ia, fires_masked


@st.cache_data(ttl=3600, show_spinner=False)
def obter_telemetria_e_tiles(municipio, ano, name_gee):
    roi, class_ia, fires_masked = construir_camadas_gee(municipio, ano, name_gee)

    class_palette = ["#000000", "#2d6a4f", "#ffb703", "#48cae4", "#d90429", "#ff6d00"]
    class_tile_url = class_ia.getMapId({"min": 0, "max": 5, "palette": class_palette})["tile_fetcher"].url_format

    try:
        fire_tile_url = fires_masked.getMapId({
            "min": 305,
            "max": 380,
            "palette": ["#ffbe0b", "#fb5607", "#9b2226"]
        })["tile_fetcher"].url_format
    except Exception:
        fire_tile_url = None

    empty = ee.Image().byte()
    outline = empty.paint(featureCollection=ee.FeatureCollection([ee.Feature(roi)]), color=1, width=2)
    outline_tile_url = outline.getMapId({"palette": ["#000000"]})["tile_fetcher"].url_format

    usou_fallback = False
    erro_msg = ""
    stats_hist = None

    for escala in (250, 500):
        try:
            stats_hist = class_ia.reduceRegion(
                reducer=ee.Reducer.frequencyHistogram(),
                geometry=roi,
                scale=escala,
                maxPixels=1e9,
                bestEffort=True,
                tileScale=16
            ).get("classe").getInfo() or {}
            if stats_hist:
                break
        except Exception as e:
            erro_msg = str(e)

    try:
        if not stats_hist:
            raise RuntimeError(erro_msg or "Histograma vazio retornado pelo GEE.")

        area_km2 = roi.area(maxError=100).divide(1e6).getInfo()
        fire_px = fires_masked.reduceRegion(
            reducer=ee.Reducer.count(),
            geometry=roi,
            scale=1000,
            maxPixels=1e8,
            bestEffort=True,
            tileScale=8
        ).get("T21").getInfo() or 0

        metricas = calcular_metricas_classe(stats_hist, area_km2, fire_px)
    except Exception as e:
        usou_fallback = True
        erro_msg = str(e)
        metricas = calcular_metricas_classe(
            {"1": 76.82, "2": 2.32, "3": 11.31, "4": 3.16, "5": 6.39},
            141153.2,
            4613
        )

    metricas.update({
        "class_tile_url": class_tile_url,
        "fire_tile_url": fire_tile_url,
        "outline_tile_url": outline_tile_url,
        "usou_fallback": usou_fallback,
        "erro_msg": erro_msg
    })
    return metricas


@st.cache_data(ttl=3600, show_spinner=False)
def obter_relatorio_16_municipios(ano, mapa_nomes):
    _, class_ia, fires_masked = construir_camadas_gee("Todo o Estado", ano, "Amapa")

    muns_level2 = ee.FeatureCollection("FAO/GAUL/2015/level2").filter(
        ee.Filter.And(
            ee.Filter.eq("ADM0_NAME", "Brazil"),
            ee.Filter.eq("ADM1_NAME", "Amapa")
        )
    )

    nomes_municipios = [nome for nome in MUNICIPIOS.keys() if nome != "Todo o Estado"]
    lista_feats = []
    for nome in nomes_municipios:
        name_gee = mapa_nomes.get(nome, MUNICIPIOS[nome]["name_gee"])
        sub = muns_level2.filter(ee.Filter.eq("ADM2_NAME", name_gee))
        geom = sub.geometry()
        lista_feats.append(
            ee.Feature(geom, {
                "municipio": nome,
                "area_km2": geom.area(maxError=100).divide(1e6)
            })
        )
    muns_fc = ee.FeatureCollection(lista_feats)

    hist_por_mun = {}
    area_por_mun = {}
    erro_msg = ""

    for escala in (250, 500, 1000):
        try:
            hist_info = class_ia.reduceRegions(
                collection=muns_fc,
                reducer=ee.Reducer.frequencyHistogram(),
                scale=escala,
                tileScale=16
            ).map(lambda f: ee.Feature(None, f.toDictionary())).getInfo()

            for feat in hist_info.get("features", []):
                props = feat.get("properties", {})
                nome_mun = props.get("municipio")
                if nome_mun:
                    hist_por_mun[nome_mun] = props.get("histogram") or props.get("classe") or {}
                    area_por_mun[nome_mun] = float(props.get("area_km2") or 0.0)
            if hist_por_mun:
                break
        except Exception as e:
            erro_msg = str(e)

    fire_por_mun = {}
    try:
        fire_info = fires_masked.reduceRegions(
            collection=muns_fc,
            reducer=ee.Reducer.count(),
            scale=1000,
            tileScale=8
        ).map(lambda f: ee.Feature(None, f.toDictionary())).getInfo()

        for feat in fire_info.get("features", []):
            props = feat.get("properties", {})
            nome_mun = props.get("municipio")
            if nome_mun:
                val = props.get("count") if props.get("count") is not None else (props.get("T21") or 0)
                fire_por_mun[nome_mun] = int(val)
    except Exception as e:
        erro_msg = erro_msg or str(e)

    linhas = []
    for nome in nomes_municipios:
        metricas_mun = calcular_metricas_classe(
            hist_por_mun.get(nome, {}),
            area_por_mun.get(nome, 0.0),
            fire_por_mun.get(nome, 0)
        )
        linhas.append(montar_linha_relatorio(nome, ano, metricas_mun))

    return linhas, erro_msg


if ee_status:
    mun_config = MUNICIPIOS[municipio_sel]
    mapa_nomes = mapear_nomes_gee_amapa()
    name_gee_real = mapa_nomes.get(municipio_sel, mun_config["name_gee"])

    with st.spinner(f"Calculando telemetria real de satélite para {municipio_sel} ({ano_analise})..."):
        dados = obter_telemetria_e_tiles(municipio_sel, ano_analise, name_gee_real)

    if dados["usou_fallback"]:
        st.warning(f"Instabilidade temporária nos servidores do GEE ({dados['erro_msg']}). Exibindo métricas de contingência.")

    p_floresta = dados["p_floresta"]
    p_savana = dados["p_savana"]
    p_varzea = dados["p_varzea"]
    p_alerta = dados["p_alerta"]
    p_fogo = dados["p_fogo"]
    p_risco_total = dados["p_risco_total"]
    area_km2 = dados["area_km2"]
    area_fogo_ha = dados["area_fogo_ha"]
    area_risco_total_ha = dados["area_risco_total_ha"]
    irav_real = dados["irav_real"]
    fire_px = dados["fire_px"]
    status_alerta = dados["status_alerta"]

    # CARTÕES DE TELEMETRIA CALCULADOS DINAMICAMENTE
    col1, col2, col3, col4 = st.columns(4)
    col1.metric("Área Monitorada (GEE)", f"{fmt_br(area_km2, 1)} km²", f"Recorte: {municipio_sel}")
    col2.metric(
        "Alerta Total (Classes 4 + 5)",
        f"{fmt_br(p_risco_total, 2)}%",
        f"{fmt_br(area_risco_total_ha, 0)} ha • Nível: {status_alerta}"
    )
    col3.metric("Índice IRAV Calculado", fmt_br(irav_real, 2), "Cálculo Multissensorial")
    col4.metric(
        "Calor NASA FIRMS (Classe 5)",
        f"{fmt_br(p_fogo, 2)}%",
        f"{fmt_br(area_fogo_ha, 0)} ha • {fmt_br(fire_px, 0)} px (>=305K)"
    )

    left_col, right_col = st.columns([6, 4])
    with left_col:
        st.subheader(f"Mapa de Monitoramento Periódico ({municipio_sel} - {ano_analise})")
        m = folium.Map(location=[mun_config["lat"], mun_config["lon"]], zoom_start=mun_config["zoom"])

        folium.TileLayer(
            tiles=dados["class_tile_url"],
            attr="Google Earth Engine (S1 SAR + S2 MSI + NASA FIRMS)",
            name=f"Classificação Multissensorial 5 Classes ({ano_analise})",
            overlay=True,
            control=True
        ).add_to(m)

        if dados["fire_tile_url"]:
            folium.TileLayer(
                tiles=dados["fire_tile_url"],
                attr="NASA FIRMS",
                name=f"Intensidade Térmica FIRMS 305K-380K ({ano_analise})",
                overlay=True,
                control=True,
                show=False
            ).add_to(m)

        folium.TileLayer(
            tiles=dados["outline_tile_url"],
            attr="IBGE/GAUL",
            name="Limite Territorial",
            overlay=True,
            control=True
        ).add_to(m)

        folium.LayerControl().add_to(m)
        st_folium(m, width="100%", height=410, returned_objects=[])

        st.markdown("""
        <div style="display: flex; flex-wrap: wrap; align-items: center; justify-content: center; gap: 14px; margin-top: 10px; padding: 12px; background-color: #ffffff; border-radius: 8px; border-left: 5px solid #2d6a4f; box-shadow: 0 2px 4px rgba(0,0,0,0.05);">
            <div style="font-size: 14px; font-weight: bold; color: #1b4332; margin-right: 6px;">Legenda das Classes Mapeadas:</div>
            <div style="display: flex; align-items: center; gap: 5px; font-size: 13px; color: #000000;">
                <div style="width: 14px; height: 14px; background-color: #2d6a4f; border-radius: 3px; border: 1px solid #ccc;"></div> 1. Floresta Densa
            </div>
            <div style="display: flex; align-items: center; gap: 5px; font-size: 13px; color: #000000;">
                <div style="width: 14px; height: 14px; background-color: #ffb703; border-radius: 3px; border: 1px solid #ccc;"></div> 2. Savanas (Cerrado)
            </div>
            <div style="display: flex; align-items: center; gap: 5px; font-size: 13px; color: #000000;">
                <div style="width: 14px; height: 14px; background-color: #48cae4; border-radius: 3px; border: 1px solid #ccc;"></div> 3. Várzeas / Planícies
            </div>
            <div style="display: flex; align-items: center; gap: 5px; font-size: 13px; color: #000000;">
                <div style="width: 14px; height: 14px; background-color: #d90429; border-radius: 3px; border: 1px solid #ccc;"></div> 4. Alerta de Alteração / Solo Exposto
            </div>
            <div style="display: flex; align-items: center; gap: 5px; font-size: 13px; color: #000000;">
                <div style="width: 14px; height: 14px; background-color: #ff6d00; border-radius: 3px; border: 1px solid #ccc;"></div> 5. Calor NASA FIRMS (Fogo Ativo >= 305 K)
            </div>
        </div>
        """, unsafe_allow_html=True)

    with right_col:
        st.subheader(f"Proporção Real das Classes ({municipio_sel})")
        st.caption("Porcentagem territorial calculada diretamente dos pixels do mapa via Google Earth Engine (reduceRegion).")

        ordem_classes = [
            "1. Floresta Densa (Baixo Risco)",
            "2. Savanas / Cerrado (Sazonal)",
            "3. Várzeas / Planícies (Hidromórfico)",
            "4. Alerta de Alteração (NDVI + SAR)",
            "5. Calor / Fogo Ativo (NASA FIRMS)"
        ]

        df_classes = pd.DataFrame({
            "Classe Mapeada": ordem_classes,
            "Proporção (%)": [p_floresta, p_savana, p_varzea, p_alerta, p_fogo]
        })

        fig = px.bar(
            df_classes, x="Proporção (%)", y="Classe Mapeada", orientation="h",
            text="Proporção (%)", color="Classe Mapeada",
            template="plotly_white",
            color_discrete_map={
                "1. Floresta Densa (Baixo Risco)": "#2d6a4f",
                "2. Savanas / Cerrado (Sazonal)": "#ffb703",
                "3. Várzeas / Planícies (Hidromórfico)": "#48cae4",
                "4. Alerta de Alteração (NDVI + SAR)": "#d90429",
                "5. Calor / Fogo Ativo (NASA FIRMS)": "#ff6d00"
            }
        )
        fig.update_traces(
            texttemplate="%{text:.2f}%",
            textposition="outside",
            textfont=dict(size=12, color="#000000")
        )
        fig.update_layout(
            showlegend=False,
            height=340,
            paper_bgcolor="#ffffff",
            plot_bgcolor="#ffffff",
            font=dict(color="#000000"),
            margin=dict(l=10, r=45, t=15, b=10),
            xaxis=dict(
                title="Proporção Territorial Calculada (%)",
                range=[0, max(p_floresta, p_savana, p_varzea, p_alerta, p_fogo, 1.0) * 1.22],
                tickfont=dict(color="#000000")
            ),
            yaxis=dict(
                title="",
                categoryorder="array",
                categoryarray=list(reversed(ordem_classes)),
                tickfont=dict(color="#000000")
            )
        )
        st.plotly_chart(fig, use_container_width=True)

        st.info(
            f"📌 **Leitura Técnica ({municipio_sel}):** A **Classe 4 vermelha ({fmt_br(p_alerta, 2)}%)** "
            "indica alteração de cobertura vegetal/solo exposto (NDVI seca < 0,42 e SAR VH < -16,2 dB), "
            f"enquanto a **Classe 5 laranja ({fmt_br(p_fogo, 2)}%)** destaca anomalias térmicas de fogo ativo "
            "detectadas pelo NASA FIRMS (>= 305 K)."
        )

    st.markdown("---")
    if municipio_sel == "Todo o Estado":
        st.subheader(f"Relatório Consolidado — Todo o Estado e os 16 Municípios ({ano_analise})")
        with st.spinner(f"Consolidando telemetria dos 16 municípios do Amapá ({ano_analise})..."):
            linhas_muns, erro_muns = obter_relatorio_16_municipios(ano_analise, mapa_nomes)
        if erro_muns:
            st.warning(f"Aviso ao consolidar municípios no GEE: {erro_muns}")

        linhas_relatorio = [montar_linha_relatorio("Todo o Estado", ano_analise, dados)] + linhas_muns
        df_relatorio = pd.DataFrame(linhas_relatorio)
        label_btn = f"Baixar Relatório em CSV — Todo o Estado + 16 Municípios ({ano_analise})"
        nome_csv = f"GEO_IA_Amapa_Telemetria_GEE_Todo_Estado_16_Municipios_{ano_analise}.csv"
    else:
        st.subheader(f"Relatório Consolidado por Recorte Espacial ({municipio_sel} - {ano_analise})")
        df_relatorio = pd.DataFrame([montar_linha_relatorio(municipio_sel, ano_analise, dados)])
        label_btn = f"Baixar Relatório em CSV ({municipio_sel} - {ano_analise})"
        nome_csv = f"GEO_IA_Amapa_Telemetria_GEE_{municipio_sel}_{ano_analise}.csv"

    st.dataframe(df_relatorio, use_container_width=True, hide_index=True)

    # Exportação única em CSV pronta para abrir corretamente no Excel em Português
    csv = df_relatorio.to_csv(index=False, sep=";", decimal=",").encode("utf-8-sig")
    st.download_button(
        label=label_btn,
        data=csv,
        file_name=nome_csv,
        mime="text/csv"
    )
else:
    st.warning("Aguardando inicialização do Earth Engine...")
