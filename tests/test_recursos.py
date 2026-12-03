"""Pruebas de recursos.py (Overpass/OpenStreetMap simulado)."""
import pytest
import requests

import recursos
from ciudad import Ciudad
from errores import ErrorConexion, ErrorServicio, TiempoAgotado


@pytest.fixture
def ogden():
    return Ciudad("Ogden", "Estados Unidos", 41.223, -111.97383)


def elemento(nombre=None, lat=41.23, lon=-111.97, **etiquetas):
    tags = dict(etiquetas)
    if nombre:
        tags["name"] = nombre
    return {"type": "node", "id": 1, "lat": lat, "lon": lon, "tags": tags}


def test_cada_categoria_tiene_filtros():
    import config
    for nombre in config.CATEGORIAS.values():
        assert recursos.FILTROS[nombre], nombre


def test_construir_consulta(ogden):
    q = recursos.construir_consulta("Bancos de alimentos", ogden)
    assert '"amenity"="food_bank"' in q and "around:10000,41.223000,-111.973830" in q
    assert q.startswith("[out:json]")


def test_categoria_desconocida(ogden):
    with pytest.raises(ValueError):
        recursos.construir_consulta("Casinos", ogden)


def test_busca_y_ordena_por_cercania(red, ogden):
    red.overpass = {"elements": [
        elemento("Lejano", lat=41.30, lon=-111.97),
        elemento("Cercano", lat=41.224, lon=-111.974, phone="+1 801 555 0100",
                 website="https://ejemplo.org", opening_hours="Mo-Fr 09:00-17:00",
                 **{"addr:street": "Calle Uno", "addr:housenumber": "12", "addr:city": "Ogden"}),
    ]}
    info = recursos.buscar_recursos(ogden, "Bancos de alimentos")
    assert info["total"] == 2 and info["sin_nombre"] == 0
    primero = info["resultados"][0]
    assert primero["nombre"] == "Cercano"
    assert primero["direccion"] == "Calle Uno 12, Ogden"
    assert primero["telefono"] == "+1 801 555 0100"
    assert primero["horario"] == "Mo-Fr 09:00-17:00"
    assert info["resultados"][1]["nombre"] == "Lejano"
    metodo, datos = red.llamadas_a("overpass")[0][1], red.llamadas_a("overpass")[0][3]
    assert "food_bank" in datos["data"]


def test_lugares_sin_nombre_no_se_inventan(red, ogden):
    red.overpass = {"elements": [elemento(None), elemento("Con nombre")]}
    info = recursos.buscar_recursos(ogden, "Refugios")
    assert [r["nombre"] for r in info["resultados"]] == ["Con nombre"]
    assert info["sin_nombre"] == 1


def test_datos_faltantes_se_muestran_como_no_registrado(red, ogden):
    red.overpass = {"elements": [elemento("Solo nombre")]}
    info = recursos.buscar_recursos(ogden, "Refugios")
    texto = recursos.formatear_resultados(ogden, "Refugios", info)
    assert "Dirección: no registrado" in texto and "Teléfono: no registrado" in texto
    assert "OpenStreetMap" in texto


def test_elementos_tipo_way_usan_center(red, ogden):
    red.overpass = {"elements": [{"type": "way", "id": 2, "center": {"lat": 41.224, "lon": -111.974},
                                  "tags": {"name": "Escuela Norte"}}]}
    assert recursos.buscar_recursos(ogden, "Centros educativos")["resultados"][0]["distancia_km"] < 1


def test_sin_resultados_informa_claramente(red, ogden):
    info = recursos.buscar_recursos(ogden, "Refugios")
    assert info["total"] == 0
    texto = recursos.formatear_resultados(ogden, "Refugios", info)
    assert "No se encontraron recursos" in texto
    assert "mapa puede estar incompleto" in texto


def test_limita_la_cantidad_mostrada(red, ogden):
    red.overpass = {"elements": [elemento(f"Lugar {i}", lat=41.23 + i / 1000) for i in range(30)]}
    info = recursos.buscar_recursos(ogden, "Servicios sociales")
    texto = recursos.formatear_resultados(ogden, "Servicios sociales", info)
    assert "Se encontraron 30" in texto and "Mostrando 15" in texto
    assert "Lugar 14" in texto and "Lugar 16" not in texto


def test_servicio_saturado(red, ogden):
    red.overpass = {"elements": [], "remark": "runtime error: Query timed out"}
    with pytest.raises(ErrorServicio):
        recursos.buscar_recursos(ogden, "Refugios")


def test_respuesta_inesperada(red, ogden):
    red.overpass = {"algo": "raro"}
    with pytest.raises(ErrorServicio):
        recursos.buscar_recursos(ogden, "Refugios")


@pytest.mark.parametrize("error, esperado", [
    (requests.exceptions.ConnectionError(), ErrorConexion),
    (requests.exceptions.Timeout(), TiempoAgotado),
])
def test_errores_de_red(red, ogden, error, esperado):
    red.error = error
    with pytest.raises(esperado):
        recursos.buscar_recursos(ogden, "Refugios")


@pytest.mark.parametrize("codigo", [429, 504])
def test_overpass_ocupado(red, ogden, codigo):
    red.status["overpass"] = codigo
    with pytest.raises(ErrorServicio):
        recursos.buscar_recursos(ogden, "Refugios")


# --- Servidores de respaldo (el servidor público de Overpass a veces da 502) ---------
import config  # noqa: E402
from conftest import RespuestaFalsa  # noqa: E402

BUENO = {"elements": [{"type": "node", "id": 1, "lat": 41.224, "lon": -111.974,
                       "tags": {"name": "Banco de Alimentos Norte"}}]}


@pytest.fixture
def servidores(monkeypatch):
    """Simula varios servidores Overpass: ``servidores({url: respuesta_o_excepcion, ...})``."""
    llamadas = []

    def instalar(plan):
        def falso_post(url, params=None, data=None, headers=None, timeout=None):
            llamadas.append(url)
            accion = plan[url]
            if isinstance(accion, Exception):
                raise accion
            return accion
        monkeypatch.setattr(requests, "post", falso_post)
        return llamadas
    return instalar


def test_hay_servidor_principal_y_respaldos():
    urls = config.URLS_OVERPASS
    assert urls[0] == config.URL_OVERPASS and len(urls) >= 2 and len(set(urls)) == len(urls)


def test_si_el_principal_da_502_se_usa_el_respaldo(servidores, ogden):
    principal, respaldo = config.URLS_OVERPASS[0], config.URLS_OVERPASS[1]
    plan = {u: RespuestaFalsa(BUENO) for u in config.URLS_OVERPASS}
    plan[principal] = RespuestaFalsa({}, 502)
    llamadas = servidores(plan)
    info = recursos.buscar_recursos(ogden, "Bancos de alimentos")
    assert info["resultados"][0]["nombre"] == "Banco de Alimentos Norte"
    assert llamadas == [principal, respaldo]               # no sigue probando si el respaldo funciona


def test_si_el_principal_no_responde_se_usa_el_respaldo(servidores, ogden):
    plan = {u: RespuestaFalsa(BUENO) for u in config.URLS_OVERPASS}
    plan[config.URLS_OVERPASS[0]] = requests.exceptions.ReadTimeout()
    llamadas = servidores(plan)
    assert recursos.buscar_recursos(ogden, "Refugios")["total"] == 1
    assert len(llamadas) == 2


def test_si_el_principal_esta_saturado_se_usa_el_respaldo(servidores, ogden):
    plan = {u: RespuestaFalsa(BUENO) for u in config.URLS_OVERPASS}
    plan[config.URLS_OVERPASS[0]] = RespuestaFalsa({"elements": [], "remark": "runtime error: timeout"})
    servidores(plan)
    assert recursos.buscar_recursos(ogden, "Refugios")["total"] == 1


def test_si_no_hay_internet_no_se_insiste_con_los_respaldos(servidores, ogden):
    llamadas = servidores({u: requests.exceptions.ConnectionError() for u in config.URLS_OVERPASS})
    with pytest.raises(ErrorConexion):
        recursos.buscar_recursos(ogden, "Refugios")
    assert len(llamadas) == 1


def test_si_todos_fallan_se_informa_con_mensaje_claro(servidores, ogden):
    llamadas = servidores({u: RespuestaFalsa({}, 502) for u in config.URLS_OVERPASS})
    with pytest.raises(ErrorServicio) as info:
        recursos.buscar_recursos(ogden, "Refugios")
    assert len(llamadas) == len(config.URLS_OVERPASS)
    assert "502" in str(info.value)
    assert "(OpenStreetMap)" in str(info.value)           # conserva sus mayúsculas
    assert str(info.value).startswith("El servicio de mapas")


def test_todos_agotan_el_tiempo(servidores, ogden):
    servidores({u: requests.exceptions.Timeout() for u in config.URLS_OVERPASS})
    with pytest.raises(TiempoAgotado):
        recursos.buscar_recursos(ogden, "Refugios")


def test_respaldos_configurables_y_sin_duplicados():
    import os
    import subprocess
    import sys
    raiz = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    env = {**os.environ, "URL_OVERPASS": "https://a.example/api",
           "URL_OVERPASS_RESPALDO": "https://b.example/api, https://a.example/api ,"}
    r = subprocess.run([sys.executable, "-c", "import config; print(config.URLS_OVERPASS)"],
                       cwd=raiz, env=env, capture_output=True, text=True, timeout=30)
    assert r.stdout.strip() == "('https://a.example/api', 'https://b.example/api')"
