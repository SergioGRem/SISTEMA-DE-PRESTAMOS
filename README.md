# Sistema de Préstamos Personales – Préstamos Castillo

Para la demo local actual consulta [el manual de tesorería, caja y pruebas](MANUAL_COSTA_NORTE.md) y [la guía Android](GUIA_DEMO.md). La guía local tiene prioridad sobre los ejemplos antiguos de instalación.

Sistema web de gestión de préstamos personales para 5 agencias (**Chimbote, Trujillo, Chiclayo, Tumbes y Piura**), construido con **Python + Django**.

## Cómo ejecutar el sistema

Para la exposición en Windows usa [GUIA_DEMO.md](GUIA_DEMO.md) e iniciar_demo.ps1. La cartera local existente se conserva. No ejecutes la inicialización de abajo sobre una cartera restaurada. Consulta la [auditoría académica y legal](AUDITORIA_COSTA_NORTE.md) antes de considerar cualquier uso real.

```powershell
# 1. Activar entorno virtual
.\.venv\Scripts\Activate.ps1

# 2. (Solo la primera vez) Crear base de datos, agencias, usuarios y datos demo
python manage.py migrate
python manage.py inicializar_sistema --demo

# 3. Levantar el servidor
python manage.py runserver
```

Abre en el navegador: http://127.0.0.1:8000/

## Credenciales iniciales

| Rol | Usuario | Contraseña | Alcance |
|---|---|---|---|
| **Administrador general** | `admin` | `admin123` | Todas las agencias, configuración, modo pruebas, panel `/admin/` |
| **Gerente de agencia** | `gerente_trujillo`, `gerente_chimbote`, `gerente_chiclayo`, `gerente_tumbes`, `gerente_piura` | `prestamos123` | Su agencia + firma de contratos + paso a judicial + avisos |
| **Cajero / Asesor** | `cajero_trujillo`, `cajero_chimbote`, `cajero_chiclayo`, `cajero_tumbes`, `cajero_piura` | `prestamos123` | Su agencia: registro de clientes, préstamos y cobro de cuotas |

## Reglas implementadas

- **Lista inicial:** muestra únicamente préstamos de la sucursal del usuario logueado que están vigentes en el mes actual más todos los morosos. Los **pagados**, **judiciales** y de **otras sucursales** están ocultos salvo búsqueda o filtro explícito.
- **Colores:** 🔴 Rojo (moroso), 🟡 Amarillo (vence hoy), 🟢 Verde (vence esta semana), ⚫ Negro (pagado).
- El ejemplo usa TEA de 30 % y método francés. Los nuevos préstamos vencen cada 30 días exactos; se conservan sin cambios los cronogramas históricos ya pactados.
- **Cronograma y contrato.** Tras la aceptación, otro responsable firma y archiva el PDF suscrito. El cajero confirma la entrega desde la caja abierta y se genera el cronograma.
- Un titular puede tener varios préstamos. Los pendientes, activos y judiciales ocupan su importe original dentro del límite global de S/ 10 000. La cancelación libera el importe y la anulación del pago final lo vuelve a ocupar.
- La mora académica del 1 % diario se suspende desde el día siguiente al abono vencido hasta fin de mes y se reanuda sobre el saldo pendiente. No usar esta tasa para créditos reales.
- **Pagos y comprobante:** Efectivo (con cálculo de vuelto), **Yape con QR** de la empresa y Transferencia bancaria (con validación de N° de operación único) + ticket PDF imprimible con QR y envío por WhatsApp.
- **Modo Pruebas (para clase):** menú `Modo pruebas` (solo `admin`) para permitir préstamos desde S/ 1, fechas de préstamo de años anteriores y **fecha simulada del sistema** para probar colores y mora en vivo.

## Módulos Empresariales (Fases 1 a 4)

- **Fase 1 – Control de Caja y Antifraude:**
  - La anulación requiere gerente autorizado o administrador, motivo y último pago vigente. En Yape demo se conserva el uso del aviso y del número de operación aun al anular. El arqueo suma el importe académico vigente y concilia por separado S/ 1 real por operación.
  - **Arqueo / Cierre de Caja Diario** (`/caja/` + PDF A4 firmable) desglosado por Efectivo, Yape y Transferencia y por cada cajero.
  - **Verificación pública por QR** (`/verificar/<token>/`) firmada criptográficamente en cada ticket de 80mm.
- **Fase 2 – Ventanilla Ágil y Gerencia:**
  - Validación de DNI y cálculo informativo de cuota al registrar el préstamo. El cronograma se crea al confirmar el desembolso.
  - **Panel Gerencial** (`/gerencia/`) con KPIs de capital colocado, saldo, mora, recaudación y tasa de morosidad por agencia.
  - **Gestión de Personal** (`/usuarios/`) para que el Administrador gestione gerentes y cajeros de las 5 sedes sin entrar al panel técnico.
- **Fase 3 – Seguridad y Auditoría:**
  - **Bitácora inmutable** (`/bitacora/`) con fecha, usuario, sede, IP y detalle de toda operación crítica.
  - Bloqueo temporal de login tras 5 intentos fallidos, validación/redimensionado seguro de imágenes subidas, páginas 403/404/500 y endpoint `/health/`.
- **Fase 4 – Infraestructura Plug & Play:**
  - Adaptador **Supabase Storage / S3** (`django-storages[s3]`), consulta RENIEC por DNI o RUC personal `10 + DNI + dígito` y comando diario `python manage.py tarea_diaria --backup-dir backups`. La tarea clasifica automáticamente la mora de 367 días como cobranza judicial interna; debe ejecutarse diariamente en el entorno desplegado.

## Conectar con Supabase (PostgreSQL en la nube)

El proyecto ya incluye `psycopg[binary]`, `dj-database-url` y `python-dotenv` configurados en `config/settings.py`.

1. Copia `.env.example` como `.env` en la raíz del proyecto.
2. En tu panel de **Supabase** → botón **Connect** → pestaña **URI** (recomendado **Session Pooler, puerto 5432**; si usas Transaction Pooler puerto 6543 también funciona automáticamente):
   ```env
   DATABASE_URL=postgresql://postgres.[TU-PROJECT-REF]:[TU-PASSWORD]@aws-0-sa-east-1.pooler.supabase.com:5432/postgres
   ```
3. Ejecuta las migraciones y la carga inicial contra Supabase:
   ```powershell
   .\.venv\Scripts\python manage.py migrate
   .\.venv\Scripts\python manage.py inicializar_sistema
   ```

## Ejecutar pruebas automáticas

```powershell
.\.venv\Scripts\python manage.py test
```

