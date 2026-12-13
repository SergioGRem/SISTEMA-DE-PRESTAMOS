# Préstamos Castillo · Guion de exposición y operación local

Actualización del 12 de diciembre de 2026. Usa datos ficticios. Entra en [la demo](http://127.0.0.1:8090/) y comprueba la fecha del sistema. Si ya está abierta, evita lanzar otra instancia. Para iniciar desde cero en otra sesión consulta [la guía de Windows y Android](GUIA_DEMO.md). Evita cambiar la fecha simulada con una jornada abierta.

## Abrir caja y repartir fondos

Una remesa interna mueve efectivo registrado entre tesorería central y bóvedas de agencia o entre dos agencias. El fondo inicial es la parte que el gerente entrega al cajero. Las pantallas registran operaciones académicas sin mover dinero bancario.

| Quién | Acción en Tesorería | Resultado si los saldos empiezan en cero |
|---|---|---|
| Administrador | Registrar capital de S/ 5 000 con origen, motivo y referencia única CAP-001 | Central S/ 5 000 |
| Administrador | Enviar S/ 2 000 a Trujillo con REM-001 | Central S/ 3 000 y S/ 2 000 en tránsito |
| Gerente de Trujillo | Contar y confirmar recepción | Bóveda S/ 2 000 |
| Gerente de Trujillo | Entregar fondo inicial de S/ 1 500 al cajero con CAJ-001 | Bóveda S/ 500 y S/ 1 500 en tránsito |
| Cajero designado | Contar y pulsar **Recibir y abrir caja** | Caja S/ 1 500, bóveda S/ 500 y central S/ 3 000 |

Cada orden requiere motivo y una referencia nueva. Si hay una discrepancia antes de recibir, devuelve la orden al origen. Una entrega de caja de otra fecha debe devolverse. La sede admite una jornada diaria. Antes de cerrarla completa todas las pruebas de cobro del día.

## Cuatro demostraciones para el docente

1. Entra como cajero de Trujillo. Sin filtros, revisa los vigentes del mes y los morosos de la agencia. Busca expresamente un pagado, un judicial y un préstamo de otra agencia. Encontrar una coincidencia de otra sede no concede permiso para cobrarla.
2. Compara un vencido rojo, uno que vence hoy amarillo y otro de esta semana verde. Liquida el saldo y busca el préstamo pagado para verlo negro. Si la semana cruza de mes, el listado inicial mantiene el límite mensual.
3. Con saldo vencido de S/ 600 desde el 10 de diciembre, dos días de atraso generan S/ 12. Si el 12 se cubren esos S/ 12 y se amortizan S/ 100, queda S/ 500. Del 13 al 31 se suspende la mora. El 1 de enero se generan S/ 5 sobre ese saldo, suponiendo que no hay otros vencimientos ni abonos. Comprueba la distribución del pago. Cubrir solo la mora no amortiza deuda. Esta regla del 1 % diario pertenece al ejercicio.
4. Registra efectivo, transferencia con referencia y Yape según la [guía Android](GUIA_DEMO.md). Entrega o reimprime el ticket y abre el QR. Para probar dos yapeos cercanos, coteja por separado pagador, hora y número de operación en la app receptora. Si hay dudas, deja pendiente el cobro. Verifica que el mismo aviso y operación queden bloqueados incluso tras anular.

## Cierre y conciliación

Con S/ 1 500 iniciales, un cobro en efectivo de S/ 100, uno de S/ 600 académicos por Yape y S/ 200 por transferencia, la cobranza académica suma **S/ 900**. Si no hay más movimientos se cuentan **S/ 1 600 en billetes y monedas**. El yapeo real de **S/ 1** se concilia aparte. La transferencia tampoco entra al cajón. Un desembolso en efectivo de S/ 400 reduciría el conteo esperado a S/ 1 200.

El gerente registra entradas o retiros contra bóveda. El cajero declara cantidades por denominación y explica diferencias. El supervisor revisa el cierre y aprueba para regresar el efectivo contado a la bóveda. Descarga y reimprime el arqueo firmado. Los cobros históricos sin jornada se conservan fuera de la nueva apertura.

## Crédito y expediente

En **Nuevo préstamo**, completa el documento del titular, monto y plazo. Revisa la primera cuota, intereses, total y fechas. Antes de marcar la aceptación puedes abrir **Ver contrato**, **Hoja resumen** y **Ver cronograma**. Estos PDF son borradores y no consumen cupo. Si cambias la propuesta, vuelve a revisarla antes de aceptar. La solicitud queda pendiente tras pulsar **Registrar solicitud**.

En **Caja diaria**, el fondo inicial y el efectivo esperado se muestran separados de la cobranza. Para cobrar desde otra sede, busca el préstamo con su código y utiliza la jornada del cajero que recibe el dinero. El recibo indica las dos sedes. Gerencia agrupa estos pagos por origen y destino dentro de la recaudación ya contabilizada. En el cierre, las cantidades por denominación determinan el total y la diferencia antes de firmar.

- Registra DNI o RUC, representante y poderes si corresponde, actividad, fuente de ingresos, gastos y capacidad de pago. Revisa el cupo global de S/ 10 000. Cada préstamo pendiente, activo o judicial reserva el importe original hasta su pago final. Anular ese pago vuelve a comprometer el cupo.
- Un responsable distinto al solicitante interno revisa el expediente y adjunta el PDF firmado por las partes, de hasta 8 MB. La administración gestiona firmas de gerentes y cada gerente las de su personal. Una imagen de firma y la presencia de un PDF no acreditan identidad ni firma digital certificada.
- Con caja abierta y fondos suficientes, el cajero confirma el desembolso académico en efectivo. Entonces se activa el préstamo y se genera el cronograma. Los préstamos históricos conservan sus fechas.
- Compara el simulador, la hoja resumen y el cronograma. La TCEA es estimada con base de 360 días. Revisa la reducción de intereses antes de confirmar un prepago. Comprueba la liquidación y la constancia de no adeudo tras cancelar. Si se revierte el pago final, revisa de nuevo saldo, cupo y QR.
- En Atención registra solicitudes de privacidad, reclamos y compromisos. El seguimiento de plazos es manual. En gerencia compara capital recuperado, intereses, mora y fondos disponibles.

## Arquitectura y controles

```mermaid
flowchart LR
    Central -->|Remesa| Boveda[Bóveda de sede]
    Boveda -->|Fondo| Caja
    Caja -->|Cierre aprobado| Boveda
    Cliente --> Prestamo[Préstamo]
    Prestamo --> Cuotas --> Pago
    Caja --> Pago --> Recibo
    Android -->|TLS 8443| Aviso
    Aviso -->|Cotejo del cajero| Pago
    Recibo -->|QR 8091| Verificacion[Verificación local]
```

El sitio Django escucha en la laptop por 8090. En una red privada se exponen los dos servicios auxiliares. El lector de recibos usa HTTP. Protege los enlaces, la base y el JSON de vinculación. Evita compartir credenciales y archivos privados por chat.

## Pruebas y recuperación

En PowerShell desde la raíz, para repetir las pruebas aisladas sin conectar a Supabase ejecuta lo siguiente.

```powershell
$env:TEST_WITH_SUPABASE='0'
.\.venv\Scripts\python.exe manage.py test --settings=config.settings --noinput
```

Para crear una copia cifrada y comprobar su restauración en una carpeta temporal ejecuta `.\.venv\Scripts\python.exe respaldo_local.py`. Para extraer una copia en una carpeta nueva bajo `.recuperacion`, usa `.\.venv\Scripts\python.exe respaldo_local.py --restaurar .\.respaldos\NOMBRE.dpapi` con el nombre correspondiente. DPAPI depende del perfil de Windows de esta laptop. Protege la carpeta extraída porque contiene información privada. Nunca reemplaces la cartera activa con una copia de ejemplo.

## Alcance y pendientes

Las fases locales cubren la cartera, remesas, caja, evaluación, prepagos, expediente académico, seguimiento, permisos, reportes y pruebas. Se comprobó el flujo de fondos en una cartera aislada. Las migraciones 0009 a 0012 conservaron los datos previos de las 16 tablas de la aplicación en la cartera local.

- **Android**. Falta instalar y vincular el APK en el teléfono del titular, cargar su QR y datos, verificar notificaciones reales y escanear el recibo en otro equipo.
- **Correo y fiscalidad**. La demo deja el correo en memoria. Falta validar SMTP real. El XML de ensayo es interno. El flujo de archivo de comprobantes previamente emitidos requiere cotejo externo. El recibo de cobranza no acredita emisión ante SUNAT.
- **Revisión legal**. Consulta la [matriz de fuentes y riesgos](AUDITORIA_COSTA_NORTE.md#4-marco-peruano-y-límites-del-prototipo). El contrato conserva las cláusulas del modelo de Préstamos Castillo, incluidas sus referencias internas. La copia de revisión deja vacía la firma preimpresa. Se necesita revisar entidad, tasas, cláusulas, privacidad, registro aplicable, obligaciones de prevención, atención al consumidor y régimen tributario antes de cualquier uso real. El registro interno de reclamos no acredita el cumplimiento de un Libro de Reclamaciones.


## Modelo de Préstamos Castillo

El contrato conserva las tres páginas y las trece cláusulas originales. El número aparece al registrar la solicitud. Solo el ejemplar completo cargado por el responsable acredita que se adjuntó un documento suscrito. La aplicación no valida la autenticidad de firmas.

Los anexos son la hoja resumen (1), el cronograma (2), la constancia de desembolso (3), la información sobre datos personales (4) y la declaración de origen de fondos (5). El tercero se habilita después de la entrega. La mora del ejercicio y el pago de S/ 1 por Yape son condiciones académicas separadas. Antes de cualquier uso real se deben conciliar las diferencias con el documento, incluida la referencia a una cláusula décimo sexta ausente.

Si aparece **Revisión por cambio de prestamista**, revisa los documentos con el cliente antes de registrar una nueva aceptación. La solicitud conserva su número y cupo. La fecha y empresa anteriores quedan en la bitácora. Los documentos firmados previos conservan la identidad de origen.
