import re
import unicodedata
import streamlit as st
from datetime import datetime
import io
import gspread
import pandas as pd
import json
import base64
import httpx
from datetime import date

from google.oauth2.service_account import Credentials
from google.oauth2.credentials import Credentials as OAuthCredentials
from googleapiclient.discovery import build
from googleapiclient.http import MediaIoBaseUpload


# ============================================================
# CONFIGURACIÓN
# ============================================================

st.set_page_config(
    page_title="Control Láser NT",
    page_icon="⚡",
    layout="centered"
)

st.title("⚡ Panel de Contabilidad Láser")


# ============================================================
# CONEXIÓN GOOGLE SHEETS - CUENTA DE SERVICIO
# ============================================================

scopes_sheets = [
    "https://www.googleapis.com/auth/spreadsheets",
    "https://www.googleapis.com/auth/drive"
]

scopes_drive = [
    "https://www.googleapis.com/auth/drive"
]


@st.cache_resource
def obtener_credenciales():
    info_claves = dict(st.secrets["gcp_service_account"])

    info_claves["private_key"] = info_claves["private_key"].replace(
        "\\n",
        "\n"
    )

    return Credentials.from_service_account_info(
        info_claves,
        scopes=scopes_sheets
    )


@st.cache_resource
def conectar_google():
    try:
        credenciales = obtener_credenciales()
        return gspread.authorize(credenciales)

    except Exception as e:
        st.error(
            f"Error crítico en la configuración de la clave: {e}"
        )
        return None


cliente = conectar_google()


# ============================================================
# INICIO DE SESIÓN DEL USUARIO
# ============================================================

if not st.user.is_logged_in:

    st.info(
        "🔐 Para utilizar Google Drive necesitas iniciar sesión "
        "con tu cuenta de Google."
    )

    if st.button(
        "🔑 Iniciar sesión con Google",
        type="primary"
    ):
        st.login("google")

    st.stop()


# ============================================================
# CUENTAS AUTORIZADAS
# ============================================================
# La lista se guarda en los secretos de Streamlit, nunca aquí:
#   [acceso]
#   correos = ["uno@gmail.com", "dos@gmail.com"]
# Si la lista falta o está vacía, no entra nadie.

def cuenta_autorizada(correo, verificado, permitidos):
    if isinstance(permitidos, str):
        permitidos = [permitidos]

    lista = {
        str(c).strip().lower()
        for c in (permitidos or [])
        if str(c).strip()
    }

    return (
        verificado is True
        and str(correo or "").strip().lower() in lista
    )


if not cuenta_autorizada(
    st.user.get("email"),
    st.user.get("email_verified"),
    st.secrets.get("acceso", {}).get("correos", [])
):

    st.error(
        "⛔ Esta cuenta no tiene acceso a la aplicación."
    )

    if st.button("Salir y entrar con otra cuenta"):
        st.logout()

    st.stop()


st.success(
    f"👤 Google conectado: {st.user.email}"
)


# ============================================================
# CONEXIÓN GOOGLE DRIVE - OAUTH CON RENOVACIÓN AUTOMÁTICA
# ============================================================

def conectar_drive_usuario():

    try:
        configuracion_oauth = dict(st.secrets["google_drive_oauth"])

        credenciales_oauth = OAuthCredentials(
            token=None,
            refresh_token=configuracion_oauth["refresh_token"],
            token_uri=configuracion_oauth.get(
                "token_uri",
                "https://oauth2.googleapis.com/token"
            ),
            client_id=configuracion_oauth["client_id"],
            client_secret=configuracion_oauth["client_secret"],
            scopes=scopes_drive
        )

        return build(
            "drive",
            "v3",
            credentials=credenciales_oauth,
            cache_discovery=False
        )

    except KeyError:
        st.error(
            "Falta configurar google_drive_oauth en los secretos "
            "de Streamlit. Drive necesita un refresh_token de OAuth."
        )
        return None

    except Exception:

        st.error(
            "No se pudo preparar la conexión con Google Drive. "
            "Revisa la configuración OAuth de Drive en los secretos "
            "de Streamlit."
        )

        return None


drive = conectar_drive_usuario()


# ============================================================
# CONEXIÓN CON GOOGLE SHEETS
# ============================================================

if cliente:

    try:

        id_sheet = st.secrets["google_sheets"]["id_documento"]

        documento = cliente.open_by_key(id_sheet)

        # Por nombre, nunca por posición: puede haber más pestañas delante
        hoja_ingresos = documento.worksheet("INGRESOS")
        hoja_gastos = documento.worksheet("GASTOS")

        st.success(
            f"🟢 Conectado con éxito a: {documento.title}"
        )

    except Exception as e:

        st.error(
            f"🔴 Error al acceder a las pestañas del documento: {e}"
        )

        hoja_ingresos = None
        hoja_gastos = None

else:

    st.error(
        "🔴 No se ha podido validar la cuenta de servicio de Google."
    )

    hoja_ingresos = None
    hoja_gastos = None


# ============================================================
# GOOGLE DRIVE
# ============================================================

id_carpeta_principal = st.secrets["google_drive"][
    "id_carpeta_principal"
]


def buscar_carpeta(nombre, carpeta_padre):

    consulta = (
        f"name = '{nombre}' "
        f"and '{carpeta_padre}' in parents "
        f"and mimeType = 'application/vnd.google-apps.folder' "
        f"and trashed = false"
    )

    resultado = drive.files().list(
        q=consulta,
        spaces="drive",
        fields="files(id, name)"
    ).execute()

    archivos = resultado.get("files", [])

    if archivos:
        return archivos[0]["id"]

    return None


def obtener_carpeta_drive(nombre, carpeta_padre):

    carpeta = buscar_carpeta(
        nombre,
        carpeta_padre
    )

    if carpeta:
        return carpeta

    resultado = drive.files().create(
        body={
            "name": nombre,
            "mimeType": "application/vnd.google-apps.folder",
            "parents": [carpeta_padre]
        },
        fields="id"
    ).execute()

    return resultado["id"]


def obtener_ruta_contabilidad(tipo, fecha_factura):

    # El año y el trimestre salen de la FECHA DE LA FACTURA,
    # no del día en que se sube (importante para el IVA).
    anio = str(fecha_factura.year)

    trimestre = (
        f"T{((fecha_factura.month - 1) // 3) + 1}"
    )

    id_anio = obtener_carpeta_drive(
        anio,
        id_carpeta_principal
    )

    id_trimestre = obtener_carpeta_drive(
        trimestre,
        id_anio
    )

    id_tipo = obtener_carpeta_drive(
        tipo,
        id_trimestre
    )

    return id_tipo


def subir_archivo_drive(archivo, carpeta_id):

    contenido = archivo.getvalue()

    media = MediaIoBaseUpload(
        io.BytesIO(contenido),
        mimetype=archivo.type,
        resumable=True
    )

    archivo_drive = drive.files().create(
        body={
            "name": archivo.name,
            "parents": [carpeta_id]
        },
        media_body=media,
        fields="id, webViewLink"
    ).execute()

    return archivo_drive.get(
        "webViewLink",
        f"https://drive.google.com/file/d/{archivo_drive['id']}/view"
    )




# ============================================================
# FACTURAS DE VENTA EN PDF (opción "Crear factura")
# ============================================================

LOGO_URL = (
    "https://tienda.maderatusideas.com/cdn/shop/files/"
    "logo-mti-cabecera-transparente_6752d194-cab6-4dfc-8c46-58909828125e.png"
)


@st.cache_data(ttl=86400, show_spinner=False)
def descargar_logo():
    try:
        r = httpx.get(LOGO_URL, timeout=15, follow_redirects=True)
        r.raise_for_status()
        return r.content
    except Exception:
        return None


def euros(valor):
    texto = f"{valor:,.2f}"
    return texto.replace(",", "X").replace(".", ",").replace("X", ".") + " €"


def generar_factura_pdf(numero, fecha, lineas, cliente, forma_pago):
    """Crea la factura (simplificada o completa) y devuelve los bytes del PDF.

    lineas: lista de (descripcion, cantidad, precio_unitario_con_iva)
    cliente: dict con nombre, nif, direccion (vacíos si es particular)
    """
    from reportlab.lib.pagesizes import A4
    from reportlab.lib.units import mm
    from reportlab.lib.utils import ImageReader
    from reportlab.pdfgen import canvas

    emisor = st.secrets.get("emisor", {})
    completa = bool(cliente.get("nif"))

    total = round(sum(c * p for _, c, p in lineas), 2)
    base = round(total / 1.21, 2)
    iva = round(total - base, 2)

    buffer = io.BytesIO()
    c = canvas.Canvas(buffer, pagesize=A4)
    W, H = A4
    x = 20 * mm
    y = H - 25 * mm

    logo = descargar_logo()
    if logo:
        try:
            img = ImageReader(io.BytesIO(logo))
            iw, ih = img.getSize()
            alto = 18 * mm
            ancho = alto * iw / ih
            c.drawImage(img, W - x - ancho, y - 8 * mm, ancho, alto,
                        mask="auto")
        except Exception:
            pass

    c.setFont("Helvetica-Bold", 18)
    c.drawString(x, y, "FACTURA" if completa else "FACTURA SIMPLIFICADA")
    y -= 7 * mm
    c.setFont("Helvetica", 11)
    c.drawString(x, y, f"Nº {numero}   ·   Fecha: {fecha.strftime('%d/%m/%Y')}")

    y -= 14 * mm
    c.setFont("Helvetica-Bold", 11)
    c.drawString(x, y, "Emisor")
    c.setFont("Helvetica", 10)
    for linea in [
        f"{emisor.get('nombre', '')}  ·  Madera Tus Ideas",
        f"NIF: {emisor.get('nif', '')}",
        emisor.get("direccion", ""),
    ]:
        y -= 5 * mm
        c.drawString(x, y, linea)

    y -= 10 * mm
    c.setFont("Helvetica-Bold", 11)
    c.drawString(x, y, "Cliente")
    c.setFont("Helvetica", 10)
    datos_cliente = [cliente.get("nombre") or "Venta en persona (particular)"]
    if completa:
        datos_cliente += [f"NIF: {cliente['nif']}", cliente.get("direccion", "")]
    for linea in datos_cliente:
        y -= 5 * mm
        c.drawString(x, y, linea)

    y -= 14 * mm
    c.setFont("Helvetica-Bold", 10)
    c.drawString(x, y, "Concepto")
    c.drawRightString(W - x - 70 * mm, y, "Cant.")
    c.drawRightString(W - x - 45 * mm, y, "Tipo IVA")
    c.drawRightString(W - x, y, "Importe (IVA incl.)")
    y -= 2 * mm
    c.line(x, y, W - x, y)
    c.setFont("Helvetica", 10)
    for descripcion, cantidad, precio in lineas:
        y -= 6 * mm
        c.drawString(x, y, descripcion[:60])
        c.drawRightString(W - x - 70 * mm, y, str(cantidad))
        c.drawRightString(W - x - 45 * mm, y, "21 %")
        c.drawRightString(W - x, y, euros(cantidad * precio))
    y -= 3 * mm
    c.line(x, y, W - x, y)

    for etiqueta, valor, negrita in [
        ("Base imponible", euros(base), False),
        ("IVA 21 %", euros(iva), False),
        ("TOTAL (IVA incluido)", euros(total), True),
    ]:
        y -= 6 * mm
        c.setFont("Helvetica-Bold" if negrita else "Helvetica",
                  11 if negrita else 10)
        c.drawRightString(W - x - 30 * mm, y, etiqueta)
        c.drawRightString(W - x, y, valor)

    if forma_pago:
        y -= 14 * mm
        c.setFont("Helvetica", 9)
        c.drawString(x, y, f"Forma de pago: {forma_pago}.")

    c.setFont("Helvetica-Oblique", 9)
    c.drawString(x, 15 * mm, "Gracias por tu compra · tienda.maderatusideas.com")

    c.showPage()
    c.save()
    return buffer.getvalue(), base, iva, total


# ============================================================
# CARPETA "FACTURAS PENDIENTES" (escaneos de la impresora)
# ============================================================

class ArchivoPendiente:
    """Imita un archivo subido para reutilizar la misma lógica."""

    def __init__(self, nombre, tipo, contenido):
        self.name = nombre
        self.type = tipo
        self._contenido = contenido

    def getvalue(self):
        return self._contenido


def listar_pendientes():

    id_pendientes = (
        st.secrets["google_drive"].get("id_carpeta_pendientes")
        or buscar_carpeta("FACTURAS PENDIENTES", id_carpeta_principal)
    )

    if not id_pendientes:
        return None, []

    resultado = drive.files().list(
        q=(
            f"'{id_pendientes}' in parents and trashed = false "
            "and mimeType != 'application/vnd.google-apps.folder'"
        ),
        spaces="drive",
        fields="files(id, name, mimeType, webViewLink)",
        orderBy="createdTime"
    ).execute()

    return id_pendientes, resultado.get("files", [])


def descargar_archivo_drive(id_archivo):

    return drive.files().get_media(fileId=id_archivo).execute()


def mover_archivo_drive(id_archivo, carpeta_origen, carpeta_destino):
    """Mueve (no copia) el archivo: desaparece de PENDIENTES."""

    archivo = drive.files().update(
        fileId=id_archivo,
        addParents=carpeta_destino,
        removeParents=carpeta_origen,
        fields="id, webViewLink"
    ).execute()

    return archivo.get(
        "webViewLink",
        f"https://drive.google.com/file/d/{archivo['id']}/view"
    )


# ============================================================
# FECHA Y HORA
# ============================================================

ahora = datetime.now()

hora_str = ahora.strftime("%H:%M:%S")


# ============================================================
# LECTURA AUTOMÁTICA DE FACTURAS CON GEMINI
# ============================================================

MODELO_GEMINI = st.secrets.get("gemini", {}).get(
    "modelo", "gemini-3.5-flash-lite"
)

INSTRUCCIONES_LECTURA = """
Eres un asistente contable español. Lee esta factura o ticket de COMPRA
y devuelve SOLO un JSON con estas claves:
- proveedor: nombre comercial del emisor (texto corto)
- fecha: fecha de emisión en formato AAAA-MM-DD
- numero_factura: número de factura o ticket ("" si no aparece)
- concepto: resumen breve de lo comprado (máx. 8 palabras)
- base_imponible: número, suma de bases imponibles
- iva: número, suma de cuotas de IVA
- total: número, total pagado
- dudas: lista de textos con CADA dato importante (proveedor, número, fecha,
  base, IVA o total) que esté borroso, cortado, sea ambiguo o hayas tenido que
  suponer. Ante la mínima duda, dilo. Lista vacía solo si todo se lee con
  total claridad
- lineas: lista con cada producto comprado, cada uno con:
  - descripcion: nombre del producto tal cual (texto corto)
  - cantidad: número de unidades
  - largo_mm, ancho_mm, grosor_mm: medidas en milímetros si aparecen (0 si no)
  - precio_unitario: precio por unidad SIN IVA
  - es_insumo: true si es materia prima o consumible de producción
    (madera, tablero, MDF, contrachapado, metacrilato, LED, tira LED,
    cable, electrónica, tinta, limpiador de cabezal, embalaje, cajas,
    cristalería para personalizar); false si es herramienta, mueble,
    servicio, transporte o corte
  - categoria: una de "Madera", "Metacrilato", "Componente / LED",
    "Componente / Electrónica", "Tinta / Consumible UV", "Embalaje",
    "Cristalería / Menaje", "Otro"
  - dudoso: true si alguna medida o precio no está claro en la factura
Si hay varios tipos de IVA, suma las bases y las cuotas.
Si un dato no aparece, usa "" o 0. No inventes datos.
"""


INSTRUCCIONES_VENTA = """
Eres un asistente contable español. Lee esta factura de VENTA emitida por
el negocio y devuelve SOLO un JSON con estas claves:
- fecha: fecha de la factura en formato AAAA-MM-DD
- numero_factura: número de la factura ("" si no aparece)
- concepto: resumen breve de lo vendido, con el nº de pedido si aparece
  (máx. 12 palabras)
- total: número, total cobrado con IVA incluido
Si un dato no aparece, usa "" o 0. No inventes datos.
"""


def leer_factura_gemini(contenido, tipo_mime, instrucciones=None):
    """Envía la factura a Gemini y devuelve un diccionario con los datos."""

    clave = st.secrets.get("gemini", {}).get("api_key")

    if not clave:
        raise RuntimeError(
            "Falta la clave de Gemini en los secretos ([gemini] api_key)."
        )

    respuesta = httpx.post(
        "https://generativelanguage.googleapis.com/v1beta/models/"
        f"{MODELO_GEMINI}:generateContent",
        headers={"x-goog-api-key": clave},
        json={
            "contents": [{
                "parts": [
                    {"text": instrucciones or INSTRUCCIONES_LECTURA},
                    {"inline_data": {
                        "mime_type": tipo_mime,
                        "data": base64.b64encode(contenido).decode()
                    }}
                ]
            }],
            "generationConfig": {
                "responseMimeType": "application/json",
                "temperature": 0
            }
        },
        timeout=60
    )

    respuesta.raise_for_status()

    texto = (
        respuesta.json()["candidates"][0]["content"]["parts"][0]["text"]
    )

    return json.loads(texto)


def a_numero(valor):
    try:
        return round(float(str(valor).replace(",", ".")), 2)
    except (TypeError, ValueError):
        return 0.0


def _normalizar(texto):
    return " ".join(str(texto or "").lower().replace(".", " ").replace(",", " ").split())


def _norm_numero(n):
    """Número de factura comparable: sin signos y con O=0, I=1."""
    t = re.sub(r"[^A-Z0-9]", "", str(n or "").upper())
    return t.replace("O", "0").replace("I", "1")


def _norm_proveedor(p):
    t = unicodedata.normalize("NFD", str(p or "").lower())
    return re.sub(r"[^a-z0-9]", "", t)


def buscar_repetida(filas, proveedor, num_factura, total, fecha_txt):
    """(segura, posible): filas de GASTOS que son la misma factura.

    Misma regla que buscarRepetida_ en gmail_a_pendientes.gs: si se cambia
    una, cambiar la otra.
    """
    num = _norm_numero(num_factura)
    prov = _norm_proveedor(proveedor)
    segura = posible = None
    for fila in filas:
        fila = (list(fila) + [""] * 8)[:8]
        if str(fila[0]).strip() == "Fecha" or not str(fila[2]).strip():
            continue
        m = re.search(r"\(Fra\.\s*([^,)]+)", str(fila[3]), re.I)
        num_e = _norm_numero(m.group(1)) if m else ""
        prov_e = _norm_proveedor(fila[2])
        misma_fecha = bool(fecha_txt) and str(fila[0])[:10] == fecha_txt
        mismo_prov = bool(prov and prov_e) and (prov in prov_e or prov_e in prov)
        mismo_num = len(num) >= 4 and num == num_e
        num_distinto = bool(num and num_e) and num != num_e
        dif = abs(num_hoja(fila[6]) - total)
        if (mismo_num and (mismo_prov or dif < 0.01)) or (
            dif < 0.01 and misma_fecha and not num_distinto
        ):
            segura = segura or fila
        elif dif <= max(0.011, total * 0.0001) and (
            (mismo_prov and (not num_distinto or misma_fecha))
            or (misma_fecha and not num_distinto)
        ):
            posible = posible or fila
    return segura, (None if segura else posible)


# ============================================================
# HOJA DE INSUMOS: referencia de precios y alta de materiales
# ============================================================

ID_HOJA_INSUMOS = st.secrets.get("google_sheets", {}).get(
    "id_insumos", "1YjuWESYhlnqDxKEMhZsISpjs33OwioURpYX7Icm6Bc0"
)


def num_hoja(valor):
    """Convierte '€0,0004031', '29.768', '1.43' o 12 en número."""
    t = str(valor or "").replace("€", "").replace(" ", "").strip()
    if not t:
        return 0.0
    if "," in t:
        t = t.replace(".", "").replace(",", ".")
    elif t.count(".") == 1 and len(t.split(".")[1]) == 3 and t.split(".")[0].isdigit() and int(t.split(".")[0]) > 0 and len(t.split(".")[0]) <= 3 and t.replace(".", "").isdigit() and int(t.replace(".", "")) >= 1000:
        t = t.replace(".", "")  # separador de miles: 2.440
    try:
        return float(t)
    except ValueError:
        return 0.0


@st.cache_data(ttl=600, show_spinner=False)
def leer_insumos():
    """Devuelve las filas de la hoja de insumos (o [] si no hay acceso)."""
    try:
        hoja = cliente.open_by_key(ID_HOJA_INSUMOS).worksheet(
            "Materia Prima e Insumos"
        )
        return hoja.get_all_values()[1:]
    except Exception:
        return []


def referencia_cm2(categoria, grosor):
    """Coste por cm² de referencia para una categoría y grosor."""
    precios = []
    for f in leer_insumos():
        if len(f) < 10:
            continue
        cat_ok = categoria.split(" ")[0].lower() in f[1].lower()
        grosor_ok = not grosor or abs(num_hoja(f[6]) - grosor) < 0.6
        valor = num_hoja(f[9])
        if cat_ok and grosor_ok and valor > 0:
            precios.append(valor)
    if not precios:
        return None
    precios.sort()
    return precios[len(precios) // 2]


def factor_coste_final(lineas, total):
    """Multiplicador para pasar el precio sin IVA a coste final puesto en casa
    (IVA y envío repartidos en proporción). Si no cuadra, solo IVA (1,21)."""
    suma = sum(
        a_numero(l.get("cantidad") or 1) * a_numero(l.get("precio_unitario"))
        for l in lineas or []
    )
    total = a_numero(total)
    if suma > 0 and total > 0:
        factor = total / suma
        if 1.0 <= factor <= 2.0:
            return factor
    return 1.21


def preparar_lineas(lineas, total=0):
    """Filas propuestas para insumos, con coste FINAL (IVA y envío incluidos),
    coste/cm² y aviso de precio."""
    filas = []
    factor = factor_coste_final(lineas, total)
    for l in lineas or []:
        if not l.get("es_insumo"):
            continue
        largo = a_numero(l.get("largo_mm"))
        ancho = a_numero(l.get("ancho_mm"))
        grosor = a_numero(l.get("grosor_mm"))
        coste = round(a_numero(l.get("precio_unitario")) * factor, 2)
        categoria = str(l.get("categoria") or "Otro")
        area = round(largo * ancho / 100, 2) if largo and ancho else 0.0
        cm2 = round(coste / area, 6) if area and coste else 0.0
        aviso = "⚠️ Revisa medidas o precio" if l.get("dudoso") else ""
        ref = referencia_cm2(categoria, grosor) if cm2 else None
        if ref and cm2:
            ratio = cm2 / ref
            if ratio > 1.3:
                aviso = f"⚠️ {ratio:.1f} veces más caro por cm² que lo habitual"
            elif ratio < 0.7:
                aviso = f"⚠️ {1 / ratio:.1f} veces más barato por cm²: ¿medidas bien?"
        filas.append({
            "Añadir": True,
            "Material": str(l.get("descripcion", ""))[:80],
            "Categoría": categoria,
            "Largo (mm)": largo,
            "Ancho (mm)": ancho,
            "Grosor (mm)": grosor,
            "Coste final unidad (€, IVA y envío incl.)": coste,
            "Coste por cm² (€)": cm2,
            "Aviso": aviso,
        })
    return filas


def guardar_insumos(filas, proveedor, num_factura, fecha_txt):
    """Añade las filas marcadas a la hoja de insumos."""
    hoja = cliente.open_by_key(ID_HOJA_INSUMOS).worksheet(
        "Materia Prima e Insumos"
    )
    nuevas = []
    for f in filas:
        if not f.get("Añadir"):
            continue
        largo, ancho = f["Largo (mm)"] or 0, f["Ancho (mm)"] or 0
        coste = f["Coste final unidad (€, IVA y envío incl.)"] or 0
        area = round(largo * ancho / 100, 2) if largo and ancho else ""
        cm2 = round(coste / area, 6) if area and coste else ""
        nota = f"Fra. {num_factura or 's/n'} ({fecha_txt}). Coste final con IVA y envío. Añadido desde la app."
        nuevas.append([
            f["Material"], f["Categoría"], proveedor, "",
            largo or "", ancho or "", f["Grosor (mm)"] or "",
            coste, area, cm2, nota
        ])
    if nuevas:
        hoja.append_rows(nuevas, value_input_option="USER_ENTERED")
        leer_insumos.clear()
    return len(nuevas)


# Los datos leídos se aplican a los campos ANTES de dibujarlos
if "lectura_pendiente" in st.session_state:
    for clave_campo, valor in st.session_state.pop(
        "lectura_pendiente"
    ).items():
        st.session_state[clave_campo] = valor


# ============================================================
# SELECCIÓN DE OPERACIÓN
# ============================================================

opcion = st.radio(
    "Operación:",
    [
        "🛒 REGISTRAR COMPRA (Gasto)",
        "💰 REGISTRAR VENTA (Ingreso)",
        "🧾 CREAR FACTURA (venta en mano)"
    ],
    horizontal=True
)


# ============================================================
# FECHA DE LA FACTURA (decide el trimestre del IVA)
# ============================================================

if "fecha_factura" not in st.session_state:
    st.session_state["fecha_factura"] = ahora.date()

fecha_factura = st.date_input(
    "📅 Fecha de la factura:",
    max_value=ahora.date(),
    format="DD/MM/YYYY",
    key="fecha_factura"
)

fecha_str = fecha_factura.strftime("%Y-%m-%d")

st.caption(
    f"Se archivará en {fecha_factura.year} · "
    f"T{((fecha_factura.month - 1) // 3) + 1}"
)


# ============================================================
# INGRESOS
# ============================================================

if "REGISTRAR VENTA" in opcion:

    st.markdown("### 📈 Nuevo Ingreso (Venta)")

    if hoja_ingresos is not None:

        try:

            filas_existentes = len(
                hoja_ingresos.get_all_values()
            )

            codigo_factura = (
                f"F-{ahora.strftime('%Y')}-"
                f"{filas_existentes:03d}"
            )

        except Exception:

            codigo_factura = "F-ERROR"

    else:

        codigo_factura = "F-ERROR"


    st.info(
        f"Número de Factura asignado: "
        f"**{codigo_factura}**"
    )


    st.markdown("#### 📎 Justificante")


    # ========================================================
    # CÁMARA - 1080p
    # ========================================================

    foto_ingreso = st.camera_input(
        "📷 Hacer foto del justificante",
        resolution="1080p"
    )


    archivo_ingreso = st.file_uploader(
        "📎 Adjuntar justificante "
        "(PDF, foto, ticket o factura)",
        type=[
            "pdf",
            "jpg",
            "jpeg",
            "png"
        ],
        accept_multiple_files=False,
        key="archivo_ingreso"
    )


    archivo_final = (
        foto_ingreso
        if foto_ingreso is not None
        else archivo_ingreso
    )


    # ========================================================
    # LEER FACTURA DE VENTA AUTOMÁTICAMENTE
    # ========================================================

    if archivo_final is not None and st.button(
        "🤖 Leer factura automáticamente",
        key="leer_venta"
    ):

        with st.spinner("Leyendo la factura..."):

            try:

                tipo_mime = (
                    getattr(archivo_final, "type", None)
                    or "image/jpeg"
                )

                datos = leer_factura_gemini(
                    archivo_final.getvalue(),
                    tipo_mime,
                    INSTRUCCIONES_VENTA
                )

                pendiente = {
                    "v_concepto": str(datos.get("concepto", "")),
                    "v_total": a_numero(datos.get("total")),
                }

                try:
                    fecha_leida = date.fromisoformat(
                        str(datos.get("fecha", ""))[:10]
                    )
                    if fecha_leida <= ahora.date():
                        pendiente["fecha_factura"] = fecha_leida
                except ValueError:
                    pass

                st.session_state["lectura_pendiente"] = pendiente
                st.session_state["venta_num_leido"] = str(
                    datos.get("numero_factura", "")
                ).strip()
                st.session_state["lectura_venta_ok"] = True
                st.rerun()

            except Exception as e:

                st.error(
                    "No se pudo leer la factura automáticamente. "
                    f"Rellena los datos a mano. ({e})"
                )


    if st.session_state.pop("lectura_venta_ok", False):

        st.success(
            "✅ Factura leída. REVISA los datos antes de guardar."
        )

    num_leido = st.session_state.get("venta_num_leido", "")

    if num_leido and num_leido != codigo_factura:

        st.warning(
            f"⚠️ La factura dice **{num_leido}** pero la app va a "
            f"asignar **{codigo_factura}**. No guardes hasta que "
            "coincidan."
        )


    concepto = st.text_input(
        "Concepto del pedido:",
        key="v_concepto"
    )


    total_cobrado = st.number_input(
        "Total cobrado con IVA (€):",
        min_value=0.0,
        step=1.0,
        key="v_total"
    )


    if st.button(
        "💾 Guardar ingreso",
        type="primary"
    ):

        if hoja_ingresos is None:

            st.error(
                "No hay conexión con la hoja de ingresos."
            )

        elif not concepto.strip():

            st.warning(
                "Introduce el concepto del pedido."
            )

        elif total_cobrado <= 0:

            st.warning(
                "Introduce un importe mayor que 0 €."
            )

        else:

            base = total_cobrado / 1.21

            iva = total_cobrado - base

            link_drive = ""

            error_drive = None


            # ------------------------------------------------
            # INTENTAR SUBIR JUSTIFICANTE
            # ------------------------------------------------

            if archivo_final is not None:

                try:

                    carpeta_ingresos = (
                        obtener_ruta_contabilidad(
                            "INGRESOS",
                            fecha_factura
                        )
                    )

                    link_drive = subir_archivo_drive(
                        archivo_final,
                        carpeta_ingresos
                    )

                except Exception:

                    error_drive = (
                        "Comprueba la autorización OAuth de Drive y "
                        "el acceso a la carpeta principal."
                    )


            # ------------------------------------------------
            # GUARDAR SIEMPRE EL INGRESO EN SHEETS
            # ------------------------------------------------

            try:

                hoja_ingresos.append_row(
                    [
                        fecha_str,
                        hora_str,
                        codigo_factura,
                        concepto,
                        round(base, 2),
                        round(iva, 2),
                        round(total_cobrado, 2),
                        link_drive
                    ],
                    value_input_option="USER_ENTERED"
                )


                if error_drive:

                    st.warning(
                        "⚠️ Ingreso guardado en Sheets, "
                        "pero no se pudo subir el justificante a Drive."
                    )

                    st.error(
                        f"Detalle del error de Drive: {error_drive}"
                    )

                else:

                    st.success(
                        "✅ Ingreso registrado correctamente."
                    )


                if link_drive:

                    st.markdown(
                        f"📎 [Abrir justificante en Google Drive]"
                        f"({link_drive})"
                    )


            except Exception as e:

                st.error(
                    f"❌ Error al guardar el ingreso: {e}"
                )


# ============================================================
# CREAR FACTURA (venta en mano)
# ============================================================

elif "CREAR FACTURA" in opcion:

    st.markdown("### 🧾 Crear factura (venta en mano)")

    emisor = st.secrets.get("emisor", {})

    if not emisor.get("nif"):

        st.error(
            "Faltan los datos del emisor en los secretos de la app "
            "([emisor] nombre, nif, direccion)."
        )

    elif hoja_ingresos is None:

        st.error("No hay conexión con la hoja de ingresos.")

    else:

        ultima_fecha = None

        try:
            filas = hoja_ingresos.get_all_values()
            filas_existentes = len(filas)
            numero = f"F-{fecha_factura.year}-{filas_existentes:03d}"
            if filas_existentes > 1:
                ultima_fecha = date.fromisoformat(filas[-1][0][:10])
        except Exception:
            numero = None

        if ultima_fecha and fecha_factura < ultima_fecha:
            st.error(
                f"⛔ La última factura es del "
                f"{ultima_fecha.strftime('%d/%m/%Y')}. Esta no puede "
                "llevar una fecha anterior (la numeración tiene que ir "
                "en orden de fecha)."
            )
            numero = None

        if numero:
            st.info(f"Número de factura: **{numero}**")

        with st.form("crear_factura", clear_on_submit=True):

            articulo = st.text_input("Artículo:")

            col1, col2 = st.columns(2)
            cantidad = col1.number_input(
                "Cantidad:", min_value=1, step=1, value=1
            )
            precio = col2.number_input(
                "Precio por unidad con IVA (€):", min_value=0.0, step=1.0
            )

            forma_pago = st.selectbox(
                "Forma de pago:",
                ["Efectivo", "Bizum", "Tarjeta", "Transferencia", ""]
            )

            nombre_cliente = st.text_input("Nombre del cliente (opcional):")

            with st.expander("Cliente empresa o autónomo (factura completa)"):
                nif_cliente = st.text_input("NIF del cliente:")
                direccion_cliente = st.text_input(
                    "Dirección fiscal del cliente:"
                )

            enviar = st.form_submit_button(
                "🧾 Crear y registrar factura", type="primary"
            )

        if enviar:

            if not numero:
                st.error("No se pudo calcular el número de factura.")
            elif not articulo.strip() or precio <= 0:
                st.warning("Indica el artículo y un precio mayor que 0 €.")
            elif nif_cliente.strip() and not (
                nombre_cliente.strip() and direccion_cliente.strip()
            ):
                st.warning(
                    "Para la factura completa faltan el nombre "
                    "y la dirección del cliente."
                )
            else:
                try:
                    cliente_datos = {
                        "nombre": nombre_cliente.strip(),
                        "nif": nif_cliente.strip().upper(),
                        "direccion": direccion_cliente.strip(),
                    }
                    pdf, base, iva, total = generar_factura_pdf(
                        numero,
                        fecha_factura,
                        [(articulo.strip(), int(cantidad), float(precio))],
                        cliente_datos,
                        forma_pago,
                    )

                    carpeta = obtener_ruta_contabilidad(
                        "INGRESOS", fecha_factura
                    )
                    link_drive = subir_archivo_drive(
                        ArchivoPendiente(
                            f"Factura {numero}.pdf", "application/pdf", pdf
                        ),
                        carpeta,
                    )

                    concepto = articulo.strip()
                    if cantidad > 1:
                        concepto += f" (x{int(cantidad)})"
                    if cliente_datos["nombre"]:
                        concepto += f" · {cliente_datos['nombre']}"

                    hoja_ingresos.append_row(
                        [fecha_str, hora_str, numero, concepto,
                         base, iva, total, link_drive],
                        value_input_option="USER_ENTERED",
                    )

                    st.session_state["factura_creada"] = {
                        "numero": numero,
                        "pdf": pdf,
                        "link": link_drive,
                    }

                except Exception as e:
                    st.error(f"❌ No se pudo crear la factura: {e}")

        creada = st.session_state.get("factura_creada")

        if creada:

            st.success(
                f"✅ Factura {creada['numero']} creada y registrada."
            )

            st.download_button(
                "📤 Descargar / compartir la factura",
                data=creada["pdf"],
                file_name=f"Factura {creada['numero']}.pdf",
                mime="application/pdf",
            )

            st.markdown(f"📎 [Abrir en Google Drive]({creada['link']})")

            if st.button("Nueva factura"):
                del st.session_state["factura_creada"]
                st.rerun()


# ============================================================
# GASTOS
# ============================================================

else:

    st.markdown(
        "### 📉 Nuevo Gasto (Compra / Inversión)"
    )


    # Mensaje del último guardado (sobrevive al reinicio de la página)
    aviso = st.session_state.pop("aviso_guardado", None)

    if aviso:
        st.success(aviso[0])
        if aviso[1]:
            st.markdown(
                f"📎 [Abrir justificante en Google Drive]({aviso[1]})"
            )


    # ========================================================
    # FACTURAS PENDIENTES (escaneadas en Drive)
    # ========================================================

    archivo_pendiente = None
    pendiente_info = None
    id_carpeta_pendientes = None
    SIN_PENDIENTE = "— Ninguna: subir un archivo nuevo —"

    try:
        id_carpeta_pendientes, pendientes = listar_pendientes()
    except Exception:
        pendientes = []
        st.caption("⚠️ No se pudo revisar la carpeta de pendientes.")

    if pendientes:

        nombres = [SIN_PENDIENTE] + [f["name"] for f in pendientes]

        elegido = st.selectbox(
            f"📥 Facturas pendientes en Drive ({len(pendientes)})",
            nombres,
            key="pend_sel"
        )

        if elegido != SIN_PENDIENTE:

            pendiente_info = next(
                f for f in pendientes if f["name"] == elegido
            )

            if st.session_state.get("pend_id") != pendiente_info["id"]:

                with st.spinner("Descargando la factura..."):
                    st.session_state["pend_bytes"] = (
                        descargar_archivo_drive(pendiente_info["id"])
                    )
                    st.session_state["pend_id"] = pendiente_info["id"]

            archivo_pendiente = ArchivoPendiente(
                pendiente_info["name"],
                pendiente_info["mimeType"],
                st.session_state["pend_bytes"]
            )

            st.markdown(
                f"👀 [Ver la factura]({pendiente_info.get('webViewLink', '')})"
                " · al guardar se moverá a su trimestre."
            )


    st.markdown("#### 📎 Justificante")


    if archivo_pendiente is not None:
        st.caption("Usando la factura pendiente seleccionada.")


    archivo_gasto = st.file_uploader(
        "📎 Adjuntar justificante "
        "(PDF, foto, ticket o factura)",
        type=[
            "pdf",
            "jpg",
            "jpeg",
            "png"
        ],
        accept_multiple_files=False,
        key="archivo_gasto"
    )


    # ========================================================
    # CÁMARA - 1080p
    # ========================================================

    foto_gasto = st.camera_input(
        "📷 O haz una foto del justificante",
        resolution="1080p"
    )


    archivo_final = (
        archivo_pendiente
        or foto_gasto
        or archivo_gasto
    )


    # ========================================================
    # LEER FACTURA AUTOMÁTICAMENTE
    # ========================================================

    if archivo_final is not None and st.button(
        "🤖 Leer factura automáticamente"
    ):

        with st.spinner("Leyendo la factura..."):

            try:

                tipo_mime = (
                    getattr(archivo_final, "type", None)
                    or "image/jpeg"
                )

                datos = leer_factura_gemini(
                    archivo_final.getvalue(),
                    tipo_mime
                )

                pendiente = {
                    "g_proveedor": str(datos.get("proveedor", "")),
                    "g_concepto": str(datos.get("concepto", "")),
                    "g_num_factura": str(
                        datos.get("numero_factura", "")
                    ),
                    "g_total": a_numero(datos.get("total")),
                    "g_base": a_numero(datos.get("base_imponible")),
                    "g_iva": a_numero(datos.get("iva")),
                }

                try:
                    fecha_leida = date.fromisoformat(
                        str(datos.get("fecha", ""))[:10]
                    )
                    if fecha_leida <= ahora.date():
                        pendiente["fecha_factura"] = fecha_leida
                        fecha_dudosa = False
                    else:
                        fecha_dudosa = True
                except ValueError:
                    fecha_dudosa = True

                # Todo lo que no esté claro se enseña antes de guardar
                dudas = datos.get("dudas") or []
                dudas = [str(d) for d in (dudas if isinstance(dudas, list) else [dudas])]
                if fecha_dudosa:
                    dudas.append("la fecha no se ha podido leer: ponla a mano")
                for campo, nombre in (
                    ("g_proveedor", "proveedor"),
                    ("g_num_factura", "número de factura"),
                    ("g_total", "total"),
                ):
                    if not pendiente[campo]:
                        dudas.append(f"no aparece el {nombre}")
                if pendiente["g_base"] and abs(
                    pendiente["g_base"] + pendiente["g_iva"] - pendiente["g_total"]
                ) > 0.05:
                    dudas.append("la base más el IVA no cuadra con el total")
                st.session_state["dudas_lectura"] = dudas

                st.session_state["lectura_pendiente"] = pendiente
                st.session_state["insumos_propuestos"] = preparar_lineas(
                    datos.get("lineas"), datos.get("total")
                )
                st.session_state["lectura_ok"] = True
                st.rerun()

            except Exception as e:

                st.error(
                    "No se pudo leer la factura automáticamente. "
                    f"Rellena los datos a mano. ({e})"
                )


    if st.session_state.pop("lectura_ok", False):

        st.success(
            "✅ Factura leída. REVISA los datos antes de guardar."
        )

        if st.session_state.get("dudas_lectura"):
            st.warning(
                "⚠️ Datos que no se leen claros, compruébalos en el papel:\n\n"
                + "\n".join(f"- {d}" for d in st.session_state["dudas_lectura"])
            )


    st.markdown("#### 🧾 Datos de la factura")


    proveedor = st.text_input(
        "Proveedor (ej: xTool, Gestor):",
        key="g_proveedor"
    )


    concepto_gasto = st.text_input(
        "Concepto del gasto:",
        key="g_concepto"
    )


    num_factura_gasto = st.text_input(
        "Nº de factura (opcional):",
        key="g_num_factura"
    )


    total_pagado = st.number_input(
        "Total pagado (€):",
        min_value=0.0,
        step=1.0,
        key="g_total"
    )


    col_base, col_iva = st.columns(2)

    with col_base:
        base_leida = st.number_input(
            "Base imponible (€):",
            min_value=0.0,
            step=1.0,
            key="g_base",
            help="Si lo dejas en 0 se calcula con IVA del 21 %."
        )

    with col_iva:
        iva_leido = st.number_input(
            "IVA soportado (€):",
            min_value=0.0,
            step=1.0,
            key="g_iva"
        )


    # ========================================================
    # MATERIALES DETECTADOS → HOJA DE INSUMOS
    # ========================================================

    insumos_editados = None

    if st.session_state.get("insumos_propuestos"):

        st.markdown("#### 🪵 Materiales detectados para insumos")

        if any(f["Aviso"] for f in st.session_state["insumos_propuestos"]):
            st.warning(
                "Hay líneas con aviso: revisa medidas y precio antes de guardar. "
                "Si es un error de cobro, reclámalo al proveedor."
            )

        st.caption(
            "Desmarca lo que no quieras guardar y corrige lo necesario. "
            "Se añadirá a la hoja de insumos al guardar el gasto."
        )

        insumos_editados = st.data_editor(
            pd.DataFrame(st.session_state["insumos_propuestos"]),
            key="editor_insumos",
            use_container_width=True,
            num_rows="fixed",
            hide_index=True,
            disabled=["Coste por cm² (€)", "Aviso"],
        ).fillna(0).to_dict("records")


    # No desactivar este botón al pulsarlo: Streamlit descarta la pulsación
    # de un botón desactivado y el gasto no se guarda. Los duplicados los
    # evitan la firma y la comprobación en GASTOS de más abajo.
    pulsado_guardar = st.button(
        "💾 Guardar gasto",
        type="primary"
    )

    # Firma del gasto: evita guardarlo dos veces seguidas (doble pulsación)
    firma_gasto = (
        _normalizar(proveedor),
        num_factura_gasto.strip().lower(),
        round(total_pagado, 2),
        fecha_str,
    )

    ya_registrado = None
    posible_repetida = None
    sin_comprobar = False

    if pulsado_guardar and hoja_gastos is not None and proveedor.strip() and total_pagado > 0:

        if st.session_state.get("ultimo_gasto_firma") == firma_gasto:
            ya_registrado = ["(este mismo gasto se acaba de guardar)"]
        else:
            try:
                filas_gastos = hoja_gastos.get_all_values()
            except Exception:
                filas_gastos = []
                sin_comprobar = True
            ya_registrado, posible_repetida = buscar_repetida(
                filas_gastos,
                proveedor,
                num_factura_gasto,
                total_pagado,
                fecha_str
            )

    if pulsado_guardar:

        if ya_registrado is not None:

            st.info(
                "ℹ️ Este gasto ya estaba registrado"
                + (
                    f" ({ya_registrado[2]}, {ya_registrado[6]} €, "
                    f"guardado el {ya_registrado[0]})."
                    if len(ya_registrado) >= 7
                    else "."
                )
                + " No se ha vuelto a guardar."
            )

        elif hoja_gastos is None:

            st.error(
                "No hay conexión con la hoja de gastos."
            )

        elif sin_comprobar:

            st.error(
                "No he podido comprobar si esta factura ya está apuntada. "
                "NO se ha guardado: vuelve a pulsar Guardar gasto en un momento."
            )

        elif not proveedor.strip():

            st.warning(
                "Introduce el proveedor."
            )

        elif not concepto_gasto.strip():

            st.warning(
                "Introduce el concepto del gasto."
            )

        elif total_pagado <= 0:

            st.warning(
                "Introduce un importe mayor que 0 €."
            )

        elif (
            posible_repetida is not None
            and st.session_state.get("repetida_avisada") != firma_gasto
        ):

            # Primera pulsación: avisar. Segunda con los mismos datos: guardar.
            st.session_state["repetida_avisada"] = firma_gasto

            st.warning(
                "⚠️ Puede que esta factura ya esté apuntada: "
                f"{posible_repetida[2]} · {posible_repetida[3]} · "
                f"{posible_repetida[6]} € · {posible_repetida[0]}. "
                "NO se ha guardado. Si es otra compra distinta, pulsa "
                "Guardar gasto otra vez."
            )

        else:

            if base_leida > 0:

                base = base_leida

                iva = (
                    iva_leido
                    if iva_leido > 0
                    else total_pagado - base_leida
                )

            else:

                base = total_pagado / 1.21

                iva = total_pagado - base

            link_drive = ""

            error_drive = None


            # ------------------------------------------------
            # INTENTAR SUBIR JUSTIFICANTE
            # ------------------------------------------------

            if archivo_final is not None:

                try:

                    carpeta_gastos = (
                        obtener_ruta_contabilidad(
                            "GASTOS",
                            fecha_factura
                        )
                    )

                    if archivo_pendiente is not None:

                        link_drive = mover_archivo_drive(
                            pendiente_info["id"],
                            id_carpeta_pendientes,
                            carpeta_gastos
                        )

                    else:

                        link_drive = subir_archivo_drive(
                            archivo_final,
                            carpeta_gastos
                        )

                except Exception:

                    error_drive = (
                        "Comprueba la autorización OAuth de Drive y "
                        "el acceso a la carpeta principal."
                    )


            # ------------------------------------------------
            # GUARDAR SIEMPRE EL GASTO EN SHEETS
            # ------------------------------------------------

            try:

                hoja_gastos.append_row(
                    [
                        fecha_str,
                        hora_str,
                        proveedor,
                        (
                            f"{concepto_gasto} (Fra. {num_factura_gasto})"
                            if num_factura_gasto.strip()
                            else concepto_gasto
                        ),
                        round(base, 2),
                        round(iva, 2),
                        round(total_pagado, 2),
                        link_drive
                    ],
                    value_input_option="USER_ENTERED"
                )

                # Recordar lo guardado para no repetirlo con otra pulsación
                st.session_state["ultimo_gasto_firma"] = firma_gasto


                if error_drive:

                    st.warning(
                        "⚠️ Gasto guardado en Sheets, "
                        "pero no se pudo subir el justificante a Drive."
                    )

                    st.error(
                        f"Detalle del error de Drive: {error_drive}"
                    )

                else:

                    # Materiales a la hoja de insumos
                    texto_insumos = ""

                    if insumos_editados:

                        try:
                            n = guardar_insumos(
                                insumos_editados,
                                proveedor,
                                num_factura_gasto,
                                fecha_factura.strftime("%d/%m/%Y")
                            )
                            if n:
                                texto_insumos = f" {n} material(es) añadidos a insumos."
                        except Exception as e:
                            texto_insumos = (
                                " ⚠️ No se pudieron guardar los insumos "
                                f"({e}). ¿Está compartida la hoja de insumos "
                                "con la cuenta de servicio?"
                            )

                    st.session_state.pop("insumos_propuestos", None)
                    st.session_state.pop("editor_insumos", None)

                    # Guardado completo: aviso y formulario limpio
                    st.session_state["aviso_guardado"] = (
                        "✅ Gasto registrado correctamente"
                        + (
                            " y factura movida de PENDIENTES a su trimestre."
                            if archivo_pendiente is not None
                            else "."
                        ) + texto_insumos,
                        link_drive
                    )

                    st.session_state["lectura_pendiente"] = {
                        "pend_sel": SIN_PENDIENTE,
                        "g_proveedor": "",
                        "g_concepto": "",
                        "g_num_factura": "",
                        "g_total": 0.0,
                        "g_base": 0.0,
                        "g_iva": 0.0,
                    }

                    st.session_state.pop("pend_id", None)
                    st.session_state.pop("pend_bytes", None)

                    st.rerun()


                if link_drive:

                    st.markdown(
                        f"📎 [Abrir justificante en Google Drive]"
                        f"({link_drive})"
                    )


            except Exception as e:

                st.error(
                    f"❌ Error al guardar el gasto: {e}"
                )
