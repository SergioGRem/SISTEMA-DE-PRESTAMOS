from django.contrib import admin
from django.contrib.auth.admin import UserAdmin

from .models import Agencia, Bitacora, Cliente, Configuracion, Cuota, Notificacion, Pago, Prestamo, Usuario


@admin.register(Usuario)
class UsuarioAdmin(UserAdmin):
    list_display = ('username', 'first_name', 'last_name', 'rol', 'agencia', 'is_active')
    list_filter = ('rol', 'agencia', 'is_active')
    fieldsets = UserAdmin.fieldsets + (('Empresa', {'fields': ('rol', 'agencia')}),)
    add_fieldsets = UserAdmin.add_fieldsets + (
        ('Empresa', {'fields': ('first_name', 'last_name', 'rol', 'agencia')}),
    )

    def save_model(self, request, obj, form, change):
        # El rol Administrador da acceso a este panel; el personal de agencia no.
        if obj.rol == Usuario.ADMIN:
            obj.is_staff = True
        super().save_model(request, obj, form, change)


@admin.register(Configuracion)
class ConfiguracionAdmin(admin.ModelAdmin):
    fieldsets = (
        ('Empresa', {'fields': ('nombre_empresa', 'razon_social', 'ruc', 'direccion_empresa')}),
        ('Condiciones del préstamo', {'fields': (
            'tea', 'mora_diaria', 'monto_minimo', 'monto_maximo', 'plazo_minimo', 'plazo_maximo',
            'dias_entre_cuotas', 'edad_minima', 'edad_maxima', 'dias_para_judicial', 'dias_aviso_previo')}),
        ('Medios de pago', {'fields': ('yape_numero', 'yape_titular', 'yape_qr', 'cuentas_bancarias')}),
        ('Contrato', {'fields': ('terminos_condiciones',)}),
        ('Modo pruebas', {'fields': ('modo_pruebas', 'fecha_simulada', 'monto_minimo_pruebas')}),
    )

    def has_add_permission(self, request):
        return not Configuracion.objects.exists()

    def has_delete_permission(self, request, obj=None):
        return False


@admin.register(Agencia)
class AgenciaAdmin(admin.ModelAdmin):
    list_display = ('nombre', 'codigo', 'direccion', 'telefono')


@admin.register(Cliente)
class ClienteAdmin(admin.ModelAdmin):
    list_display = ('dni', 'apellido_paterno', 'apellido_materno', 'nombres', 'agencia', 'celular')
    list_filter = ('agencia',)
    search_fields = ('dni', 'nombres', 'apellido_paterno', 'apellido_materno')


class CuotaInline(admin.TabularInline):
    model = Cuota
    extra = 0
    can_delete = False
    readonly_fields = [f.name for f in Cuota._meta.fields]


@admin.register(Prestamo)
class PrestamoAdmin(admin.ModelAdmin):
    list_display = ('codigo', 'cliente', 'agencia', 'monto', 'plazo_meses', 'fecha_prestamo', 'estado')
    list_filter = ('estado', 'agencia')
    search_fields = ('codigo', 'cliente__dni', 'cliente__apellido_paterno')
    inlines = [CuotaInline]

    def get_readonly_fields(self, request, obj=None):
        # Los montos y el cronograma no se editan a mano para evitar descuadres.
        return [f.name for f in Prestamo._meta.fields]

    def has_add_permission(self, request):
        return False


@admin.register(Pago)
class PagoAdmin(admin.ModelAdmin):
    list_display = ('numero_comprobante', 'prestamo', 'fecha', 'monto', 'medio', 'numero_operacion', 'usuario')
    list_filter = ('medio', 'agencia', 'fecha')
    search_fields = ('numero_comprobante', 'numero_operacion', 'prestamo__codigo', 'prestamo__cliente__dni')

    def get_readonly_fields(self, request, obj=None):
        return [f.name for f in Pago._meta.fields]

    def has_add_permission(self, request):
        return False

    def has_delete_permission(self, request, obj=None):
        return False


@admin.register(Notificacion)
class NotificacionAdmin(admin.ModelAdmin):
    list_display = ('fecha', 'tipo', 'cuota', 'enviado_email')
    list_filter = ('tipo', 'fecha')


@admin.register(Bitacora)
class BitacoraAdmin(admin.ModelAdmin):
    list_display = ('fecha_hora', 'accion', 'usuario', 'agencia', 'entidad', 'referencia', 'ip')
    list_filter = ('accion', 'agencia', 'fecha_hora')
    search_fields = ('referencia', 'detalle', 'usuario__username')

    def get_readonly_fields(self, request, obj=None):
        return [f.name for f in Bitacora._meta.fields]

    def has_add_permission(self, request):
        return False

    def has_delete_permission(self, request, obj=None):
        return False
