/**
 * MADERA TUS IDEAS · Asistente de correo
 *
 * 1) ~00:00 Guarda los adjuntos de las facturas en "FACTURAS PENDIENTES"
 *    y marca el correo con "Facturas/Procesada" para no repetirlo nunca.
 *    Después lee cada factura de PENDIENTES con Gemini, la apunta en la
 *    hoja GASTOS y la mueve a AÑO/TRIMESTRE/GASTOS. Si algo no cuadra,
 *    la deja en PENDIENTES y lo avisa en el resumen.
 * 2) ~07:00 Envía un resumen diario (ventas, pagos, envíos, gastos, facturas).
 *
 * Requiere la propiedad del script GEMINI_API_KEY (Configuración del
 * proyecto → Propiedades del script).
 *
 * USO: pega este código en script.google.com, ejecuta "instalar" una
 * sola vez y acepta los permisos. A partir de ahí funciona solo.
 *
 * Para forzar que un correo se recoja aunque no diga "factura",
 * ponle a mano la etiqueta "Facturas/Recoger".
 */

const ID_CARPETA_PENDIENTES = '1t6iW1SF7EEFN3TQIlgPMb41bp3z6exs6';
// Otras vías de entrada (28/12): el escáner puede mandar al correo o a su carpeta de Drive
const REMITENTE_ESCANER = 'epsonconnect.com';
const ID_CARPETA_ESCANER = '16ngbo_xjNIbrMUIQdcrdCZKZhoVz2QKh'; // "Epson Connect"
const VIAS_DESDE = new Date('2026-12-28T00:00:00+01:00');        // lo anterior ya está tratado
const ETIQUETA_PROCESADA = 'Facturas/Procesada';
const ETIQUETA_RECOGER = 'Facturas/Recoger';
const PALABRAS = '(factura OR facturas OR invoice OR recibo OR ticket OR "justificante de compra")';
const TIPOS_VALIDOS = ['application/pdf', 'image/jpeg', 'image/png'];
const TAMANO_MINIMO_IMAGEN = 30 * 1024; // ignora logos y firmas pequeñas

// ---- Resumen diario ----
const DESTINATARIOS_RESUMEN = 'oscarmocha1@gmail.com, paplisia2009@gmail.com';
const HORA_RESUMEN = 7;
const ID_HOJA_CONTABILIDAD = '1JYa4juKbMj5mJcqL-4eWTmXdvHXwrLG63FN8aABSgIo';
const ID_CARPETA_PRINCIPAL = '1h1HbsWqXxaK7h_S2oFo9GfKHd7vzkv9p'; // Contabilidad Láser
const MODELO_GEMINI = 'gemini-3.5-flash-lite';
const ID_HOJA_INSUMOS = '1YjuWESYhlnqDxKEMhZsISpjs33OwioURpYX7Icm6Bc0';
const CORREO_SILVIO = 'gerentemaderatusideas@gmail.com'; // avisos que resuelve Silvio
const COPIAS_A_GUARDAR = 8;      // semanas de copias de seguridad que se conservan
const HORAS_SIN_RECOGIDA = 30;   // si la tarea nocturna no corre en este tiempo, se avisa
const INSTRUCCIONES_LECTURA = [
  'Eres un asistente contable español. Lee esta factura o ticket de COMPRA',
  'y devuelve SOLO un JSON con estas claves:',
  '- proveedor: nombre comercial del emisor (texto corto)',
  '- fecha: fecha de emisión en formato AAAA-MM-DD',
  '- numero_factura: número de factura o ticket ("" si no aparece)',
  '- concepto: resumen breve de lo comprado (máx. 8 palabras)',
  '- base_imponible: número, suma de bases imponibles',
  '- iva: número, suma de cuotas de IVA',
  '- total: número, total pagado',
  '- tipo_documento: "factura" (factura o ticket de compra), "abono" (factura rectificativa,',
  '  reembolso o refund), "plan_pago" (financiación, plazos, Splitit), "captura" (captura de',
  '  pantalla de una web o app) u "otro" (presupuesto, albarán, certificado, carta, foto de un',
  '  producto, diseño o cualquier cosa que no sea una factura o ticket). Si no es una factura,',
  '  no inventes datos: deja los textos vacíos y los números a 0',
  '- lineas: lista con cada producto comprado, cada uno con: descripcion (texto corto),',
  '  cantidad (número), largo_mm, ancho_mm, grosor_mm (medidas en mm si aparecen, 0 si no),',
  '  precio_unitario (número, precio por unidad SIN IVA), es_insumo (true si es materia prima',
  '  o consumible de producción: madera, tablero, MDF, contrachapado, metacrilato, LED, cable,',
  '  electrónica, tinta, limpiador de cabezal, embalaje, cajas, vinilo, cristalería para',
  '  personalizar; false si es herramienta, mueble, servicio, transporte o corte), categoria',
  '  (una de "Madera", "Metacrilato", "Componente / LED", "Componente / Electrónica",',
  '  "Tinta / Consumible UV", "Embalaje", "Cristalería / Menaje", "Otro")',
  'Si hay varios tipos de IVA, suma las bases y las cuotas.',
  'Si un dato no aparece, usa "" o 0. No inventes datos.'
].join('\n');
const CATEGORIAS = [
  { nombre: '🚨 Avisos de seguridad y servicios', alerta: true, dominios: [
    'accounts.google.com', 'googleaistudio-noreply@google.com', 'cloudplatform-noreply@google.com',
    'payments-noreply@google.com', 'google-noreply@google.com', 'workspace-noreply@google.com',
    'streamlit.io', 'noreply@github.com'] },
  { nombre: '🛍️ Ventas y pedidos', dominios: ['etsy.com', 'shopify.com'] },
  { nombre: '💶 Pagos', dominios: ['paypal.com', 'paypal.es', 'stripe.com'] },
  { nombre: '📦 Envíos', dominios: ['correos.es', 'seur.com', 'seur.es', 'gls-spain.es', 'gls-group.eu', 'gls-group.com', 'mrw.es'] },
];


/** Ejecutar UNA vez: crea etiquetas, fija la fecha de inicio y programa la tarea diaria. */
function instalar() {
  obtenerEtiqueta_(ETIQUETA_PROCESADA);
  obtenerEtiqueta_(ETIQUETA_RECOGER);

  // Solo se recogen correos desde hoy: lo anterior ya está registrado.
  const props = PropertiesService.getScriptProperties();
  if (!props.getProperty('FECHA_INICIO')) {
    props.setProperty(
      'FECHA_INICIO',
      Utilities.formatDate(new Date(), 'Europe/Madrid', 'yyyy/MM/dd')
    );
  }

  ScriptApp.getProjectTriggers()
    .filter(t => ['recogerFacturas', 'enviarResumen'].indexOf(t.getHandlerFunction()) !== -1)
    .forEach(t => ScriptApp.deleteTrigger(t));

  ScriptApp.newTrigger('enviarResumen')
    .timeBased()
    .everyDays(1)
    .atHour(HORA_RESUMEN)
    .inTimezone('Europe/Madrid')
    .create();

  ScriptApp.newTrigger('recogerFacturas')
    .timeBased()
    .everyDays(1)
    .atHour(0)
    .inTimezone('Europe/Madrid')
    .create();

  recogerFacturas();
  Logger.log('✅ Instalado: facturas ~00:00 y resumen ~07:00 cada día.');
}


/** Tarea nocturna: recoge facturas, las registra y hace la copia semanal. Si algo falla, avisa. */
function recogerFacturas() {
  try {
    recogerFacturas_();
    PropertiesService.getScriptProperties().setProperty('ULTIMA_RECOGIDA', String(Date.now()));
  } catch (e) {
    avisarFallo_('Recogida nocturna de facturas', e);
    throw e;
  }
  try {
    copiaSeguridadSemanal_();
  } catch (e) {
    avisarFallo_('Copia de seguridad semanal', e);
  }
}


/** Guarda los adjuntos de facturas nuevas en PENDIENTES. */
function recogerFacturas_() {
  const carpeta = DriveApp.getFolderById(ID_CARPETA_PENDIENTES);
  const procesada = obtenerEtiqueta_(ETIQUETA_PROCESADA);
  const recoger = obtenerEtiqueta_(ETIQUETA_RECOGER);
  const desde = PropertiesService.getScriptProperties().getProperty('FECHA_INICIO') || '';

  const consulta =
    `has:attachment -label:${ETIQUETA_PROCESADA.replace('/', '-')} ` +
    `-in:sent -in:chats ` +
    `((${desde ? `after:${desde} ` : ''}${PALABRAS}) ` +
    `OR label:${ETIQUETA_RECOGER.replace('/', '-')} OR from:${REMITENTE_ESCANER})`;

  // Correos que os enviáis a vosotros mismos (p. ej. una foto desde el móvil): solo si es factura
  const clave = PropertiesService.getScriptProperties().getProperty('GEMINI_API_KEY');
  const propios = GmailApp.search(
    `has:attachment -label:${ETIQUETA_PROCESADA.replace('/', '-')} from:me to:me ` +
    `after:${Utilities.formatDate(VIAS_DESDE, 'Europe/Madrid', 'yyyy/MM/dd')}`, 0, 20);
  const idsPropios = propios.map(h => h.getId());
  const hilos = GmailApp.search(consulta, 0, 50).filter(h => idsPropios.indexOf(h.getId()) === -1).concat(propios);
  const ultima = Number(PropertiesService.getScriptProperties().getProperty('ULTIMA_RECOGIDA') || 0);
  let guardados = 0;
  const nombresGuardados = [];

  hilos.forEach(hilo => {
    const esPropio = idsPropios.indexOf(hilo.getId()) !== -1;
    // Conversación ya recogida con un mensaje nuevo: solo se coge lo nuevo, no todo otra vez
    const etiquetas = hilo.getLabels().map(e => e.getName());
    const soloNuevos = etiquetas.indexOf(ETIQUETA_PROCESADA) !== -1 && etiquetas.indexOf(ETIQUETA_RECOGER) === -1;
    hilo.getMessages().forEach(mensaje => {
      if (soloNuevos && mensaje.getDate().getTime() < ultima - 10 * 60000) return;
      if (esPropio && mensaje.getDate() < VIAS_DESDE) return;
      const fecha = Utilities.formatDate(mensaje.getDate(), 'Europe/Madrid', 'yyyy-MM-dd');
      const remitente = limpiar_(
        mensaje.getFrom().replace(/<.*>/, '').replace(/"/g, '').trim() || 'remitente'
      );

      mensaje.getAttachments({ includeInlineImages: false }).forEach(adjunto => {
        const nombreAdj = (adjunto.getName() || '').toLowerCase();
        const porExtension = /\.pdf$/.test(nombreAdj) ? 'application/pdf'
          : /\.(jpe?g)$/.test(nombreAdj) ? 'image/jpeg'
          : /\.png$/.test(nombreAdj) ? 'image/png' : '';
        const tipo = TIPOS_VALIDOS.indexOf(adjunto.getContentType()) !== -1
          ? adjunto.getContentType() : porExtension;
        if (!tipo) return;
        if (tipo !== 'application/pdf' && adjunto.getSize() < TAMANO_MINIMO_IMAGEN) return;

        if (esPropio && !pareceFactura_(clave, adjunto.getBytes(), tipo)) return;

        const nombre = `${fecha} ${remitente} - ${adjunto.getName()}`;
        carpeta.createFile(adjunto.copyBlob()).setName(nombre);
        nombresGuardados.push(nombre);
        guardados++;
      });
    });

    hilo.addLabel(procesada);
    hilo.removeLabel(recoger);
  });

  // Las carpetas de Drive a las que llegan el escáner y Telegram
  try {
    const deCarpetas = recogerCarpetas_(carpeta, clave);
    nombresGuardados.push.apply(nombresGuardados, deCarpetas);
    guardados += deCarpetas.length;
  } catch (e) {
    avisarFallo_('Recogida de las carpetas del escáner y Telegram', e);
  }

  // Se acumulan para el próximo resumen
  const props = PropertiesService.getScriptProperties();
  const previas = JSON.parse(props.getProperty('RECOGIDAS_PARA_RESUMEN') || '[]');
  props.setProperty(
    'RECOGIDAS_PARA_RESUMEN',
    JSON.stringify(previas.concat(nombresGuardados).slice(-100))
  );

  Logger.log(`Facturas guardadas en PENDIENTES: ${guardados}`);

  // Registro automático de todo lo que haya en PENDIENTES
  try {
    registrarPendientes();
  } catch (e) {
    anotarAccion_({ tipo: 'revisar', archivo: '(registro automático)', motivo: 'Error general: ' + e.message });
  }
}


/**
 * Pasa a PENDIENTES lo que llega a otras carpetas de Drive.
 * Escáner: todo. Telegram: solo lo que parece una factura (allí llegan también fotos y diseños).
 */
function recogerCarpetas_(pendientes, clave) {
  const nombres = [];
  const props = PropertiesService.getScriptProperties();
  const zona = 'Europe/Madrid';
  const nuevos = (idCarpeta, desde) => {
    const lista = [];
    const it = DriveApp.getFolderById(idCarpeta).getFiles();
    while (it.hasNext()) {
      const f = it.next();
      if (f.getDateCreated().getTime() > desde && TIPOS_VALIDOS.indexOf(f.getMimeType()) !== -1) lista.push(f);
    }
    return lista.sort((a, b) => a.getDateCreated() - b.getDateCreated());
  };
  const pasar = (f, via) => {
    const nombre = `${Utilities.formatDate(f.getDateCreated(), zona, 'yyyy-MM-dd')} ${via} - ${f.getName()}`;
    f.moveTo(pendientes); // conserva el mismo enlace
    f.setName(nombre);
    nombres.push(nombre);
  };

  nuevos(ID_CARPETA_ESCANER, VIAS_DESDE.getTime()).forEach(f => pasar(f, 'Escáner'));

  const idTelegram = props.getProperty('TELEGRAM_FOLDER');
  if (idTelegram) {
    const desde = Number(props.getProperty('TELEGRAM_FACTURAS_HASTA') || VIAS_DESDE.getTime());
    nuevos(idTelegram, desde).slice(0, 30).forEach(f => {
      const creado = f.getDateCreated().getTime();
      if (pareceFactura_(clave, f.getBlob().getBytes(), f.getMimeType())) pasar(f, 'Telegram');
      props.setProperty('TELEGRAM_FACTURAS_HASTA', String(creado));
    });
  }
  return nombres;
}

/** true si el documento es (o puede ser) una factura. Ante la duda o si no se puede leer, true: se revisa. */
function pareceFactura_(clave, bytes, tipo) {
  try {
    const d = leerFacturaGemini_(clave, bytes, tipo);
    const t = String(d.tipo_documento || 'factura').toLowerCase();
    return t === 'factura' || t === 'abono' || t === 'plan_pago' || (!!String(d.numero_factura || '').trim() && aNumero_(d.total) > 0);
  } catch (e) {
    return true;
  }
}

/** Número de factura comparable: sin signos y con O=0, I=1 (errores típicos al leer una foto). */
function normNumero_(n) {
  return String(n || '').toUpperCase().replace(/[^A-Z0-9]/g, '').replace(/O/g, '0').replace(/I/g, '1');
}

function normProveedor_(p) {
  return String(p || '').toLowerCase().normalize('NFD').replace(/[\u0300-\u036f]/g, '').replace(/[^a-z0-9]/g, '');
}

/**
 * Busca si una factura ya está en GASTOS, haya llegado por la vía que haya llegado.
 * segura:  mismo n.º de factura, o mismo total y fecha cuando alguna no tiene n.º.
 * posible: mismo total (con céntimos de margen) y proveedor parecido o misma fecha,
 *          salvo que las dos tengan n.º y sea distinto en otra fecha (p. ej. cuotas mensuales).
 */
function buscarRepetida_(existentes, f, zona) {
  const num = normNumero_(f.numero);
  const prov = normProveedor_(f.proveedor);
  let segura = null, posible = null;
  existentes.forEach(e => {
    const m = String(e[3]).match(/\(Fra\.\s*([^,)]+)/i);
    const numE = m ? normNumero_(m[1]) : '';
    const fechaE = e[0] instanceof Date ? Utilities.formatDate(e[0], zona, 'yyyy-MM-dd') : String(e[0]).slice(0, 10);
    const totalE = aNumero_(e[6]);
    const provE = normProveedor_(e[2]);
    const mismaFecha = !!f.fecha && fechaE === f.fecha;
    const mismoProv = !!prov && !!provE && (prov.indexOf(provE) !== -1 || provE.indexOf(prov) !== -1);
    const mismoNum = num.length >= 4 && num === numE;
    const numDistinto = !!num && !!numE && num !== numE;
    const dif = Math.abs(totalE - f.total);
    if ((mismoNum && (mismoProv || dif < 0.01)) || (dif < 0.01 && mismaFecha && !numDistinto)) segura = segura || e;
    else if (dif <= Math.max(0.011, f.total * 0.0001) &&
             ((mismoProv && (!numDistinto || mismaFecha)) || (mismaFecha && !numDistinto))) posible = posible || e;
  });
  return { segura: segura, posible: segura ? null : posible };
}

/** Motivo por el que un documento no es una factura de compra, o '' si lo es. */
function motivoNoFactura_(d) {
  const t = String(d.tipo_documento || 'factura').toLowerCase();
  if (t !== 'factura') return 'no es una factura de compra (' + t + ')';
  if (/maderatusideas|patriciagarcia/.test(normProveedor_(d.proveedor))) return 'es una factura nuestra, de venta';
  const c = (String(d.concepto || '') + ' ' + String(d.proveedor || '')).toLowerCase();
  if (/plan de pago|pago (fraccionado|aplazado)|splitit|reembolso|refund|presupuesto|albar[aá]n/.test(c)) return 'no parece una factura de compra';
  return '';
}


/** Lee cada factura de PENDIENTES, la apunta en GASTOS y la archiva en su trimestre. */
function registrarPendientes() {
  const clave = PropertiesService.getScriptProperties().getProperty('GEMINI_API_KEY');
  if (!clave) {
    anotarAccion_({ tipo: 'revisar', archivo: '(configuración)', motivo: 'Falta GEMINI_API_KEY en las propiedades del script' });
    return;
  }

  const pendientes = DriveApp.getFolderById(ID_CARPETA_PENDIENTES);
  const hoja = SpreadsheetApp.openById(ID_HOJA_CONTABILIDAD).getSheetByName('GASTOS');
  // Se lee todo y se quita la fila de títulos esté donde esté (puede moverse al ordenar)
  const existentes = hoja.getLastRow() > 0
    ? hoja.getRange(1, 1, hoja.getLastRow(), 8).getValues().filter(f => String(f[0]).trim() !== 'Fecha' && f[2] !== '')
    : [];
  const zona = 'Europe/Madrid';
  const hoy = new Date();
  const archivos = pendientes.getFiles();
  const duplicados = [];
  const porRevisar = [];
  const insumosPropuestos = [];

  while (archivos.hasNext()) {
    const archivo = archivos.next();
    const nombre = archivo.getName();
    try {
      const blob = archivo.getBlob();
      const tipo = TIPOS_VALIDOS.indexOf(blob.getContentType()) !== -1
        ? blob.getContentType()
        : (/\.pdf$/i.test(nombre) ? 'application/pdf' : /\.png$/i.test(nombre) ? 'image/png' : 'image/jpeg');

      const d = leerFacturaGemini_(clave, blob.getBytes(), tipo);
      const total = aNumero_(d.total);
      let base = aNumero_(d.base_imponible);
      let iva = aNumero_(d.iva);
      const proveedor = String(d.proveedor || '').trim();
      const numero = String(d.numero_factura || '').trim();
      const fecha = new Date(String(d.fecha || '').slice(0, 10) + 'T12:00:00');

      // ---- Comprobaciones: si algo falla, se deja para revisión manual ----
      const problemas = [];
      if (!proveedor) problemas.push('sin proveedor');
      if (!(total > 0)) problemas.push('sin total');
      if (isNaN(fecha.getTime())) problemas.push('fecha ilegible');
      else if (Utilities.formatDate(fecha, zona, 'yyyy-MM-dd') > Utilities.formatDate(hoy, zona, 'yyyy-MM-dd')) problemas.push('fecha futura');
      if (base > 0 && Math.abs(base + iva - total) > 0.05) problemas.push('base + IVA no cuadra con el total');
      if (!(base > 0)) { base = Math.round(total / 1.21 * 100) / 100; iva = Math.round((total - base) * 100) / 100; }

      const fechaTxt = isNaN(fecha.getTime()) ? '' : Utilities.formatDate(fecha, zona, 'yyyy-MM-dd');
      const repetida = buscarRepetida_(existentes, { proveedor: proveedor, numero: numero, total: total, fecha: fechaTxt }, zona);
      const duplicado = repetida.segura;

      // No es una factura de compra: nunca se apunta sola
      const noFactura = motivoNoFactura_(d);
      if (noFactura) problemas.push(noFactura);
      if (fechaTxt && hoy.getTime() - fecha.getTime() > 200 * 24 * 3600 * 1000) problemas.push('fecha muy antigua (' + fechaTxt + ')');
      if (repetida.posible) {
        problemas.push('POSIBLE REPETIDA de ' + repetida.posible[2] + ' · ' + repetida.posible[3] + ' · ' + repetida.posible[6] + ' €');
      }

      // Ya registrada: se aparta a "Duplicados" y se avisa a Silvio, que lo resuelve
      if (duplicado && !noFactura) {
        archivo.moveTo(obtenerCarpeta_('Duplicados', DriveApp.getFolderById(ID_CARPETA_PRINCIPAL)));
        const fFecha = duplicado[0] instanceof Date ? Utilities.formatDate(duplicado[0], zona, 'yyyy-MM-dd') : String(duplicado[0]);
        duplicados.push(
          `- Archivo apartado: ${nombre}\n  ${archivo.getUrl()}\n` +
          `  Leído: ${proveedor} · fra. ${numero || '(sin n.º)'} · ${total.toFixed(2)} € · ${fechaTxt}\n` +
          `  Ya en GASTOS: ${duplicado[2]} · ${duplicado[3]} · ${duplicado[6]} € · ${fFecha}\n` +
          `  Justificante registrado: ${duplicado[7] || '(sin enlace)'}`
        );
        anotarAccion_({ tipo: 'duplicado', archivo: nombre, enlace: archivo.getUrl() });
        continue;
      }

      if (problemas.length) {
        anotarAccion_({ tipo: 'revisar', archivo: nombre, motivo: problemas.join(', '), enlace: archivo.getUrl() });
        porRevisar.push({ id: archivo.getId(), nombre: nombre, motivo: problemas.join(', '), enlace: archivo.getUrl() });
        continue;
      }

      // ---- Archivar en AÑO / TRIMESTRE / GASTOS ----
      const carpetaAnio = obtenerCarpeta_(String(fecha.getFullYear()), DriveApp.getFolderById(ID_CARPETA_PRINCIPAL));
      const carpetaTrim = obtenerCarpeta_('T' + (Math.floor(fecha.getMonth() / 3) + 1), carpetaAnio);
      const carpetaGastos = obtenerCarpeta_('GASTOS', carpetaTrim);
      archivo.moveTo(carpetaGastos);

      const concepto = String(d.concepto || '').trim() + (numero ? ` (Fra. ${numero})` : '');
      const fila = [
        fechaTxt,
        Utilities.formatDate(hoy, zona, 'HH:mm:ss'),
        proveedor,
        concepto,
        Math.round(base * 100) / 100,
        Math.round(iva * 100) / 100,
        Math.round(total * 100) / 100,
        archivo.getUrl()
      ];
      hoja.appendRow(fila);
      existentes.push(fila);

      // ---- Materiales: se proponen en la pestaña 'Propuestos' de insumos ----
      try {
        insumosPropuestos.push.apply(insumosPropuestos, proponerInsumos_(d, proveedor, numero, fechaTxt, total));
      } catch (e) {
        anotarAccion_({ tipo: 'revisar', archivo: nombre, motivo: 'no se pudieron proponer los insumos (' + e.message + ')', enlace: archivo.getUrl() });
      }

      anotarAccion_({
        tipo: 'registrada', archivo: nombre, enlace: archivo.getUrl(),
        detalle: `${proveedor} · ${concepto} · ${total.toFixed(2).replace('.', ',')} € · fra. ${Utilities.formatDate(fecha, zona, 'dd/MM')}`
      });
    } catch (e) {
      anotarAccion_({ tipo: 'revisar', archivo: nombre, motivo: 'no se pudo leer (' + e.message + ')', enlace: archivo.getUrl() });
      porRevisar.push({ id: archivo.getId(), nombre: nombre, motivo: 'no se pudo leer (' + e.message + ')', enlace: archivo.getUrl() });
    }
  }

  avisarPorRevisar_(porRevisar);

  if (insumosPropuestos.length) {
    const hojaProp = obtenerHojaPropuestos_();
    hojaProp.getRange(hojaProp.getLastRow() + 1, 1, insumosPropuestos.length, insumosPropuestos[0].length)
      .setValues(insumosPropuestos);
    GmailApp.sendEmail(
      CORREO_SILVIO,
      `[Silvio] Insumos propuestos (${insumosPropuestos.length})`,
      'El script ha registrado facturas con material. Las filas propuestas están en la ' +
      "pestaña 'Propuestos' de la hoja de insumos (coste final con IVA y envío). " +
      'Silvio: enséñaselas a Óscar y, con su visto bueno, pásalas a ' +
      "'Materia Prima e Insumos' y bórralas de 'Propuestos'.\n\n" +
      insumosPropuestos.map(f => `- ${f[0]} · ${f[2]} · ${f[7]} €/ud · ${f[9]} €/cm²`).join('\n'),
      { name: 'Asistente Madera Tus Ideas' }
    );
  }

  if (duplicados.length) {
    GmailApp.sendEmail(
      CORREO_SILVIO,
      `[Silvio] Factura duplicada (${duplicados.length})`,
      'Estas facturas ya estaban registradas en GASTOS y se han apartado a ' +
      'Contabilidad Láser/Duplicados. Silvio: compruébalo, deja una sola ' +
      'entrada y cuéntaselo a Óscar en una línea.\n\n' + duplicados.join('\n\n'),
      { name: 'Asistente Madera Tus Ideas' }
    );
  }
}



/** Correo a Silvio con lo que se queda en PENDIENTES, una sola vez por archivo. */
function avisarPorRevisar_(porRevisar) {
  const props = PropertiesService.getScriptProperties();
  const avisados = JSON.parse(props.getProperty('REVISAR_AVISADOS') || '[]');
  const nuevos = porRevisar.filter(a => avisados.indexOf(a.id) === -1);
  if (nuevos.length) {
    GmailApp.sendEmail(
      CORREO_SILVIO,
      `[Silvio] Facturas por revisar (${nuevos.length})`,
      'Estos archivos siguen en FACTURAS PENDIENTES y NO se han apuntado en GASTOS. ' +
      'Silvio: abre cada uno, resuélvelo y consulta a Óscar solo si hay duda.\n\n' +
      nuevos.map(a => `- ${a.nombre}\n  Motivo: ${a.motivo}\n  ${a.enlace}`).join('\n\n'),
      { name: 'Asistente Madera Tus Ideas' }
    );
  }
  // Solo se recuerdan los que siguen en la carpeta
  props.setProperty('REVISAR_AVISADOS', JSON.stringify(porRevisar.map(a => a.id).slice(-200)));
}


/** Filas de insumos (columnas A–K) para los materiales de una factura, con coste final. */
function proponerInsumos_(d, proveedor, numero, fechaTxt, total) {
  const lineas = Array.isArray(d.lineas) ? d.lineas : [];
  const suma = lineas.reduce((t, l) => t + (aNumero_(l.cantidad) || 1) * aNumero_(l.precio_unitario), 0);
  let factor = suma > 0 && total > 0 ? total / suma : 1.21;   // IVA y envío repartidos
  if (!(factor >= 1 && factor <= 2)) factor = 1.21;
  return lineas.filter(l => l && l.es_insumo).map(l => {
    const largo = aNumero_(l.largo_mm), ancho = aNumero_(l.ancho_mm), grosor = aNumero_(l.grosor_mm);
    const coste = Math.round(aNumero_(l.precio_unitario) * factor * 100) / 100;
    const area = largo && ancho ? Math.round(largo * ancho) / 100 : '';
    const cm2 = area && coste ? Math.round(coste / area * 10000) / 10000 : '';
    return [
      String(l.descripcion || '').slice(0, 80), String(l.categoria || 'Otro'), proveedor, '',
      largo || '', ancho || '', grosor || '', coste, area, cm2,
      `Fra. ${numero || 's/n'} (${fechaTxt}). Coste final con IVA y envío. Propuesto por el script, pendiente de OK.`
    ];
  });
}

/** Pestaña 'Propuestos' de la hoja de insumos (la crea si no existe). */
function obtenerHojaPropuestos_() {
  const libro = SpreadsheetApp.openById(ID_HOJA_INSUMOS);
  let hoja = libro.getSheetByName('Propuestos');
  if (!hoja) {
    hoja = libro.insertSheet('Propuestos');
    hoja.appendRow(['Nombre del Material / Insumo', 'Categoría', 'Proveedor', 'Web / Enlace Proveedor',
      'Largo (mm)', 'Ancho (mm)', 'Grosor / Alto (mm)', 'Coste Final por Unidad (€)',
      'Área Total (cm2)', 'Coste por cm2 (€)', 'Observaciones / Notas']);
  }
  return hoja;
}

function leerFacturaGemini_(clave, bytes, tipo) {
  const pedir = () => UrlFetchApp.fetch(
    `https://generativelanguage.googleapis.com/v1beta/models/${MODELO_GEMINI}:generateContent`,
    {
      method: 'post',
      contentType: 'application/json',
      headers: { 'x-goog-api-key': clave },
      muteHttpExceptions: true,
      payload: JSON.stringify({
        contents: [{ parts: [
          { text: INSTRUCCIONES_LECTURA },
          { inline_data: { mime_type: tipo, data: Utilities.base64Encode(bytes) } }
        ] }],
        generationConfig: { responseMimeType: 'application/json', temperature: 0 }
      })
    }
  );
  let respuesta = pedir();
  for (let i = 1; i <= 2 && (respuesta.getResponseCode() === 429 || respuesta.getResponseCode() >= 500); i++) {
    Utilities.sleep(i * 5000); // saturado: se reintenta
    respuesta = pedir();
  }
  if (respuesta.getResponseCode() !== 200) {
    throw new Error('Gemini respondió ' + respuesta.getResponseCode());
  }
  const texto = JSON.parse(respuesta.getContentText()).candidates[0].content.parts[0].text;
  return JSON.parse(texto);
}


function anotarAccion_(accion) {
  const props = PropertiesService.getScriptProperties();
  const lista = JSON.parse(props.getProperty('ACCIONES_PARA_RESUMEN') || '[]');
  lista.push(accion);
  props.setProperty('ACCIONES_PARA_RESUMEN', JSON.stringify(lista.slice(-60)));
}


function obtenerCarpeta_(nombre, padre) {
  const it = padre.getFoldersByName(nombre);
  return it.hasNext() ? it.next() : padre.createFolder(nombre);
}


function aNumero_(v) {
  if (typeof v === 'number') return v;
  const t = String(v || '').replace(/[€\s]/g, '');
  return parseFloat(t.indexOf(',') !== -1 ? t.replace(/\./g, '').replace(',', '.') : t) || 0;
}


/** Resumen diario. Si falla, avisa. */
function enviarResumen() {
  try {
    enviarResumen_();
  } catch (e) {
    avisarFallo_('Resumen diario', e);
    throw e;
  }
}


/** Resumen diario: novedades de las últimas 24 h por categoría. */
function enviarResumen_() {
  const zona = 'Europe/Madrid';
  const hoy = Utilities.formatDate(new Date(), zona, 'dd/MM/yyyy');
  const todos = [].concat.apply([], CATEGORIAS.map(c => c.dominios));
  const hilos = GmailApp.search(
    `newer_than:1d -in:sent -in:chats -category:promotions -category:social -category:forums from:(${todos.join(' OR ')})`, 0, 100
  );

  const grupos = CATEGORIAS.map(c => ({ nombre: c.nombre, alerta: !!c.alerta, dominios: c.dominios, items: [] }));

  hilos.forEach(hilo => {
    const mensaje = hilo.getMessages().pop();
    const de = mensaje.getFrom().toLowerCase();
    const grupo = grupos.find(g => g.dominios.some(d => de.indexOf(d) !== -1));
    if (!grupo) return;
    grupo.items.push({
      remitente: mensaje.getFrom().replace(/<.*>/, '').replace(/"/g, '').trim(),
      asunto: mensaje.getSubject() || '(sin asunto)',
      hora: Utilities.formatDate(mensaje.getDate(), zona, 'dd/MM HH:mm'),
      enlace: 'https://mail.google.com/mail/u/0/#inbox/' + hilo.getId(),
    });
  });

  // Facturas
  const props = PropertiesService.getScriptProperties();
  const recogidas = JSON.parse(props.getProperty('RECOGIDAS_PARA_RESUMEN') || '[]');
  let pendientes = 0;
  const archivos = DriveApp.getFolderById(ID_CARPETA_PENDIENTES).getFiles();
  while (archivos.hasNext()) { archivos.next(); pendientes++; }

  const esc = t => String(t).replace(/&/g, '&amp;').replace(/</g, '&lt;').replace(/>/g, '&gt;');
  let html = `<div style="font-family:Arial,sans-serif;font-size:14px;color:#222">` +
    `<h2 style="margin:0 0 4px">☀️ Resumen Madera Tus Ideas</h2>` +
    `<div style="color:#777;margin-bottom:16px">${hoy} · últimas 24 horas</div>`;

  let total = 0;
  grupos.forEach(g => {
    if (g.alerta && !g.items.length) return;   // los avisos solo aparecen si hay alguno
    html += `<h3 style="margin:16px 0 6px${g.alerta ? ';color:#b91c1c' : ''}">${g.nombre} (${g.items.length})</h3>`;
    if (!g.items.length) {
      html += `<div style="color:#999">Sin novedades</div>`;
      return;
    }
    total += g.items.length;
    html += '<ul style="padding-left:18px;margin:0">' + g.items.map(i =>
      `<li style="margin-bottom:4px"><a href="${i.enlace}">${esc(i.asunto)}</a>` +
      ` <span style="color:#777">· ${esc(i.remitente)} · ${i.hora}</span></li>`
    ).join('') + '</ul>';
  });

  // Acciones del asistente
  const acciones = JSON.parse(props.getProperty('ACCIONES_PARA_RESUMEN') || '[]');
  const registradas = acciones.filter(a => a.tipo === 'registrada');
  const aRevisar = acciones.filter(a => a.tipo === 'revisar');
  const apartados = acciones.filter(a => a.tipo === 'duplicado');
  const enlaceA = a => a.enlace ? `<a href="${a.enlace}">${esc(a.archivo)}</a>` : esc(a.archivo);

  html += `<h3 style="margin:16px 0 6px">🤖 Acciones del asistente</h3>` +
    (registradas.length
      ? `<div>Facturas registradas automáticamente: <b>${registradas.length}</b></div>` +
        '<ul style="padding-left:18px;margin:4px 0">' +
        registradas.map(a => `<li>✅ ${esc(a.detalle)} · ${enlaceA(a)}</li>`).join('') + '</ul>'
      : '<div style="color:#999">Ninguna factura registrada</div>') +
    (aRevisar.length
      ? `<div style="margin-top:6px;color:#b45309"><b>⚠️ Necesitan tu revisión: ${aRevisar.length}</b></div>` +
        '<ul style="padding-left:18px;margin:4px 0">' +
        aRevisar.map(a => `<li>${enlaceA(a)} — ${esc(a.motivo)}</li>`).join('') + '</ul>'
      : '') +
    (apartados.length
      ? `<div style="margin-top:6px;color:#555">♻️ Duplicados apartados (los resuelve Silvio): <b>${apartados.length}</b></div>`
      : '');

  // Gastos registrados en la hoja desde el último resumen
  const hojaGastos = SpreadsheetApp.openById(ID_HOJA_CONTABILIDAD).getSheetByName('GASTOS');
  const ultimaFila = hojaGastos.getLastRow();
  const filaAnterior = Number(props.getProperty('ULTIMA_FILA_GASTOS') || ultimaFila);
  const nuevos = ultimaFila > filaAnterior
    ? hojaGastos.getRange(filaAnterior + 1, 1, ultimaFila - filaAnterior, 7).getValues()
    : [];
  const aNumero = v => typeof v === 'number' ? v : (parseFloat(String(v).replace(',', '.')) || 0);
  const totalGastos = nuevos.reduce((suma, f) => suma + aNumero(f[6]), 0);
  const euros = n => n.toFixed(2).replace('.', ',') + ' €';
  const fechaTexto = v => v instanceof Date ? Utilities.formatDate(v, zona, 'dd/MM') : String(v);

  html += `<h3 style="margin:16px 0 6px">💸 Gastos registrados (${nuevos.length})</h3>` +
    (nuevos.length
      ? '<ul style="padding-left:18px;margin:0">' + nuevos.map(f =>
          `<li style="margin-bottom:4px"><b>${esc(f[2])}</b> · ${esc(f[3])} · ` +
          `${euros(aNumero(f[6]))} <span style="color:#777">· fra. ${fechaTexto(f[0])}</span></li>`
        ).join('') + '</ul>' +
        `<div style="margin-top:4px">Total: <b>${euros(totalGastos)}</b></div>`
      : '<div style="color:#999">Ninguno desde el último resumen</div>');

  // Vigilancia: ¿ha corrido la tarea nocturna?
  const ultimaRecogida = Number(props.getProperty('ULTIMA_RECOGIDA') || 0);
  const horasSin = ultimaRecogida ? (Date.now() - ultimaRecogida) / 3600000 : null;
  if (horasSin !== null && horasSin > HORAS_SIN_RECOGIDA) {
    html += `<div style="margin-top:16px;padding:8px;background:#fde8e8;color:#9b1c1c">` +
      `<b>🚨 La recogida nocturna no se ejecuta desde hace ${Math.round(horasSin)} h.</b> ` +
      `Revisa los activadores del Apps Script.</div>`;
  }
  const ultimaCopia = props.getProperty('ULTIMA_COPIA');
  if (ultimaCopia) {
    html += `<div style="margin-top:8px;color:#777">💾 Última copia de seguridad: ${ultimaCopia}</div>`;
  }

  // Telegram (@SilvioMTI_bot): lo recibido en las últimas 24 h
  try {
    const tg = resumenTelegram();
    if (tg) {
      html += '<h3 style="margin:16px 0 6px">📨 Telegram</h3><ul style="padding-left:18px;margin:0">' +
        tg.split('\n').slice(1).map(l => '<li>' + esc(l.replace(/^- /, '')) + '</li>').join('') + '</ul>';
    }
  } catch (e) {
    html += '<div style="color:#9b1c1c">Telegram: no se pudo leer (' + esc(e.message) + ')</div>';
  }

  html += `<h3 style="margin:16px 0 6px">🧾 Facturas</h3>` +
    `<div>Recogidas del correo: <b>${recogidas.length}</b></div>` +
    (recogidas.length
      ? '<ul style="padding-left:18px;margin:4px 0">' +
        recogidas.map(n => `<li>${esc(n)}</li>`).join('') + '</ul>'
      : '') +
    `<div>Pendientes de registrar en la app: <b>${pendientes}</b></div>` +
    `</div>`;

  const numAvisos = grupos.filter(g => g.alerta).reduce((n, g) => n + g.items.length, 0);
  GmailApp.sendEmail(
    DESTINATARIOS_RESUMEN,
    `${numAvisos ? '🚨 ' + numAvisos + ' aviso(s) · ' : ''}☀️ Resumen ${hoy} · ${total} novedades · ${pendientes} facturas pendientes`,
    'Abre este correo en un lector compatible con HTML.',
    { htmlBody: html, name: 'Asistente Madera Tus Ideas' }
  );

  props.setProperty('RECOGIDAS_PARA_RESUMEN', '[]');
  props.setProperty('ULTIMA_FILA_GASTOS', String(ultimaFila));
  props.setProperty('ACCIONES_PARA_RESUMEN', '[]');
}


/** Envía un correo de alarma con el error. */
function avisarFallo_(tarea, e) {
  try {
    GmailApp.sendEmail(
      DESTINATARIOS_RESUMEN,
      `🚨 Fallo en el asistente: ${tarea}`,
      `La tarea "${tarea}" ha fallado.\n\nError: ${e && e.message ? e.message : e}\n\n` +
      `Fecha: ${Utilities.formatDate(new Date(), 'Europe/Madrid', 'dd/MM/yyyy HH:mm')}\n` +
      `Pásale este correo a Silvio para revisarlo.`,
      { name: 'Asistente Madera Tus Ideas' }
    );
  } catch (err) {
    Logger.log('No se pudo enviar el aviso: ' + err.message);
  }
}


/** Los domingos copia las hojas de contabilidad e insumos y conserva las últimas semanas. */
function copiaSeguridadSemanal_(forzar) {
  const zona = 'Europe/Madrid';
  if (!forzar && Utilities.formatDate(new Date(), zona, 'u') !== '7') return;
  const carpeta = obtenerCarpeta_('Copias de seguridad', DriveApp.getFolderById(ID_CARPETA_PRINCIPAL));
  const fecha = Utilities.formatDate(new Date(), zona, 'yyyy-MM-dd');
  [ID_HOJA_CONTABILIDAD, ID_HOJA_INSUMOS].forEach(id => {
    const original = DriveApp.getFileById(id);
    const prefijo = `Copia ${original.getName()} · `;
    original.makeCopy(prefijo + fecha, carpeta);
    // Borrar las más antiguas (a la papelera, recuperables 30 días)
    const copias = [];
    const it = carpeta.getFiles();
    while (it.hasNext()) {
      const f = it.next();
      if (f.getName().indexOf(prefijo) === 0) copias.push(f);
    }
    copias.sort((a, b) => b.getName().localeCompare(a.getName()))
      .slice(COPIAS_A_GUARDAR).forEach(f => f.setTrashed(true));
  });
  PropertiesService.getScriptProperties()
    .setProperty('ULTIMA_COPIA', Utilities.formatDate(new Date(), zona, 'dd/MM/yyyy HH:mm'));
}


/** Ejecútala a mano una vez para probar la copia de seguridad. */
function probarCopiaSeguridad() {
  copiaSeguridadSemanal_(true);
}


function obtenerEtiqueta_(nombre) {
  return GmailApp.getUserLabelByName(nombre) || GmailApp.createLabel(nombre);
}

function limpiar_(texto) {
  return texto.replace(/[\\/:*?"<>|]/g, '').slice(0, 40);
}
