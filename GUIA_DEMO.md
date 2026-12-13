# Préstamos Castillo · Demostración local con Android

## Preparar Windows

En el proyecto existente ya están el entorno Python y la base académica. Si usas la copia ZIP en otra PC, instala Python, Git para Windows (incluye OpenSSL) y ejecuta en PowerShell desde la carpeta extraída:

```powershell
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
```

## Encender la demo

Conecta PC y teléfono al mismo Wi-Fi privado. Ejecuta:

```powershell
powershell -ExecutionPolicy Bypass -File .\iniciar_demo.ps1
```

Si Windows tiene varias interfaces, consulta `ipconfig` y agrega `-IP` seguido de la dirección IPv4 de tu adaptador Wi-Fi. Mantén abierta la consola. La caja se abre en http://127.0.0.1:8090. El teléfono necesita alcanzar los puertos TCP 8443 (avisos cifrados) y 8091 (lectura del recibo académico) en la red privada. Si cambia la IP, reinicia el lanzador e importa la nueva vinculación.

## Vincular y cobrar

1. Copia a tu Android 8 o superior el APK `android/build/AvisosPrestamosCastillo.apk` y el archivo privado `.demo-local/vincular-android.json` generado por tu PC. Transfiere este último directamente al teléfono del titular.
2. Instala y abre **Avisos Préstamos Castillo**. Usa **Importar vinculación de la PC**, selecciona el JSON y autoriza el acceso a las notificaciones. La app filtra los mensajes de ingreso de S/ 1 de Yape. Si no reconoce el formato, el cobro queda pendiente. Puedes revocar el acceso en Ajustes y desvincular la PC en la app.
3. Entra en la web con el administrador académico indicado en README.md. En **Empresa, SUNAT y Yape**, carga el QR auténtico, el titular y el número receptor. Si vas a usar el flujo de caja, registra también las firmas del cajero y del gerente en **Firmas del equipo**.
4. Sigue la [apertura desde Tesorería](MANUAL_COSTA_NORTE.md). Como cajero de Trujillo, recibe el fondo, abre un préstamo vigente, elige **Registrar pago**, introduce el importe académico y selecciona **Yape**. Cada operación de Yape en este entorno solicita S/ 1 real, independientemente del importe académico.
5. El pagador escanea el QR en Yape e ingresa S/ 1. Coteja el movimiento en la app receptora, selecciona el aviso por nombre y hora en Django, escribe el número de operación y confirma. El sistema conserva el identificador utilizado e impide una segunda asignación.
6. Abre el recibo. Desde otro celular en el mismo Wi-Fi, usa la cámara para escanear el QR de verificación. Revisa el importe de Yape, el académico y el estado. Fuera de esa red se requiere configurar una URL pública de verificación.

## Lectura del arqueo

Si aplicas S/ 600 y el pagador envía S/ 1, la caja, el cierre firmado y gerencia suman S/ 600 académicos. El abono real figura por separado en la conciliación de Yape y el recibo muestra ambos importes. Al fondo inicial se suman los cobros vigentes en efectivo y entradas. Se descuentan retiros y desembolsos en efectivo. Una anulación quita los S/ 600 del total y conserva el movimiento de S/ 1 para conciliar. No devuelve dinero al pagador ni habilita reutilizar su aviso u operación.

La mora del 1 % diario es un supuesto de clase. No usar estos parámetros para préstamos reales. Consulta la auditoría en AUDITORIA_COSTA_NORTE.md.

## Alcance

La cartera de demo se crea en SQLite y tiene almacenamiento separado. El cupo de cada préstamo se libera al cancelarlo completamente. Los documentos firmados se archivan para su reimpresión. El comprobante tributario real requiere emisión con un emisor habilitado y cotejo en SUNAT. La aplicación admite archivar el XML en el entorno operativo. La demo mantiene el correo en memoria. En un entorno operativo, el envío usa las variables SMTP de config/settings.py y la tarea diaria de recordatorios.
