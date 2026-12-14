import base64
from datetime import date
from decimal import Decimal
import io

from django import forms
from django.conf import settings
from django.core.files.uploadedfile import InMemoryUploadedFile
from PIL import Image as PilImage

from .models import Agencia, Cliente, Configuracion, Pago, Prestamo, Usuario
from .servicios import calcular_edad, hoy
from .validadores import (BANCOS_PERU, MAX_VUELTO_EFECTIVO, validar_celular_peru,
                          validar_digito_verificador_dni, validar_direccion_real,
                          validar_dni_estricto, validar_nombre_persona,
                          validar_operacion_transferencia, validar_operacion_yape, validar_ruc_sunat)

MAX_IMAGE_BYTES = 3 * 1024 * 1024  # 3 MB
FORMATOS_IMAGEN = {'PNG', 'JPEG', 'WEBP'}


def validar_y_normalizar_imagen(archivo, max_ancho=1200):
    if not archivo:
        return archivo
    if archivo.size > MAX_IMAGE_BYTES:
        raise forms.ValidationError('La imagen no debe superar los 3 MB.')
    try:
        archivo.seek(0)
        img = PilImage.open(archivo)
        img.verify()
        archivo.seek(0)
        img = PilImage.open(archivo)
    except Exception:
        raise forms.ValidationError('Archivo de imagen no válido o dañado.')
    if (img.format or '').upper() not in FORMATOS_IMAGEN:
        raise forms.ValidationError('Solo se permiten imágenes PNG, JPG o WEBP.')
    if img.width > max_ancho:
        ratio = max_ancho / float(img.width)
        nuevo_alto = max(1, int(img.height * ratio))
        if img.mode not in ('RGB', 'RGBA'):
            img = img.convert('RGB')
        img = img.resize((max_ancho, nuevo_alto))
        buf = io.BytesIO()
        img.save(buf, format='PNG')
        buf.seek(0)
        return InMemoryUploadedFile(buf, 'ImageField', f'{archivo.name.rsplit(".", 1)[0]}.png',
                                    'image/png', buf.getbuffer().nbytes, None)
    archivo.seek(0)
    return archivo


class BootstrapMixin:
    def _estilizar(self):
        for nombre, campo in self.fields.items():
            w = campo.widget
            if isinstance(w, forms.CheckboxInput):
                w.attrs.setdefault('class', 'form-check-input')
            elif isinstance(w, (forms.Select, forms.SelectMultiple)):
                w.attrs.setdefault('class', 'form-select')
            else:
                w.attrs.setdefault('class', 'form-control')

    def full_clean(self):
        super().full_clean()
        if self.is_bound:
            for nombre in self._errors:
                if nombre in self.fields:
                    cls = self.fields[nombre].widget.attrs.get('class', '')
                    if 'is-invalid' not in cls:
                        self.fields[nombre].widget.attrs['class'] = f'{cls} is-invalid'.strip()


def documento_canonico(valor):
    if len(valor) == 11:
        ruc = validar_ruc_sunat(valor)
        return ruc[2:10] if ruc.startswith('10') else ruc
    return validar_dni_estricto(valor)


class ClienteForm(BootstrapMixin, forms.ModelForm):
    digito_verificador = forms.CharField(
        label='Cód. Verif.',
        max_length=1,
        required=False,
        widget=forms.TextInput(attrs={'maxlength': 1, 'placeholder': 'Opc.', 'style': 'max-width:110px;text-transform:uppercase'}),
        help_text='Opcional: carácter después del guion en el DNI físico. Si lo ingresa, se valida con Módulo 11 RENIEC.',
    )

    class Meta:
        model = Cliente
        fields = ['dni', 'razon_social', 'dni_representante', 'nombres', 'apellido_paterno', 'apellido_materno', 'fecha_nacimiento',
                  'celular', 'email', 'direccion', 'agencia', 'actividad', 'ingresos', 'gastos', 'origen_ingresos', 'poderes']
        widgets = {
            'fecha_nacimiento': forms.DateInput(attrs={'type': 'date'}, format='%Y-%m-%d'),
            'dni': forms.TextInput(attrs={'inputmode': 'numeric', 'maxlength': 11, 'pattern': r'(?:\d{8}|\d{11})', 'placeholder': 'DNI o RUC'}),
            'celular': forms.TextInput(attrs={'inputmode': 'numeric', 'maxlength': 9, 'pattern': r'9\d{8}', 'placeholder': '9XXXXXXXX'}),
            'direccion': forms.TextInput(attrs={'placeholder': 'Ej: Av. España 1240, Trujillo (mín. 6 caracteres)'}),
            'email': forms.EmailInput(attrs={'placeholder': 'correo@ejemplo.com (opcional)'}),
        }

    field_order = ['dni', 'digito_verificador', 'nombres', 'apellido_paterno', 'apellido_materno',
                   'fecha_nacimiento', 'celular', 'email', 'direccion', 'agencia']

    def __init__(self, *args, usuario=None, **kwargs):
        super().__init__(*args, **kwargs)
        self.usuario = usuario
        self.config = Configuracion.obtener()
        self.fields['email'].required = False
        self.fields['agencia'].empty_label = 'Seleccione una sede...'
        if usuario and not usuario.es_admin:
            # El personal de agencia solo registra clientes en su propia agencia
            self.fields['agencia'].queryset = Agencia.objects.filter(pk=usuario.agencia_id)
            self.fields['agencia'].initial = usuario.agencia_id
            self.fields['agencia'].disabled = True
        if self.instance.pk and self.instance.prestamos.exists():
            # Inmutabilidad de DNI cuando el cliente ya tiene historial crediticio
            self.fields['dni'].disabled = True
            self.fields['dni'].help_text = 'El DNI no se puede modificar porque el cliente ya registra préstamos.'
            self.fields['digito_verificador'].disabled = True
        self._estilizar()

    def clean_dni(self):
        if self.instance.pk and self.instance.prestamos.exists():
            return self.instance.dni
        entrada = self.cleaned_data['dni']
        dni = documento_canonico(entrada)
        if len(entrada) == 11 and entrada.startswith('10'):
            self.instance.ruc_personal = entrada
        elif self.instance.ruc_personal and self.instance.dni != dni:
            self.instance.ruc_personal = ''
        qs = Cliente.objects.filter(dni=dni)
        if self.instance.pk:
            qs = qs.exclude(pk=self.instance.pk)
        if qs.exists():
            c = qs.first()
            raise forms.ValidationError(f'Ya existe un cliente con este DNI (agencia {c.agencia}).')
        return dni

    def clean_nombres(self):
        return validar_nombre_persona(self.cleaned_data['nombres'], 'Nombres')

    def clean_apellido_paterno(self):
        return validar_nombre_persona(self.cleaned_data['apellido_paterno'], 'Apellido paterno')

    def clean_apellido_materno(self):
        return validar_nombre_persona(self.cleaned_data['apellido_materno'], 'Apellido materno')

    def clean_celular(self):
        cel = validar_celular_peru(self.cleaned_data['celular'])
        qs = Cliente.objects.filter(celular=cel)
        if self.instance.pk:
            qs = qs.exclude(pk=self.instance.pk)
        if qs.exists():
            otro = qs.first()
            raise forms.ValidationError(
                f'Este número de celular ya está registrado en otro cliente (DNI {otro.dni}).'
            )
        return cel

    def clean_direccion(self):
        return validar_direccion_real(self.cleaned_data['direccion'])

    def clean_email(self):
        email = self.cleaned_data['email'].strip().lower()
        if email:
            qs = Cliente.objects.filter(email=email)
            if self.instance.pk:
                qs = qs.exclude(pk=self.instance.pk)
            if qs.exists():
                otro = qs.first()
                raise forms.ValidationError(
                    f'Este correo ya está registrado en otro cliente (DNI {otro.dni}).'
                )
            if self.usuario and self.usuario.email and self.usuario.email.lower() == email:
                raise forms.ValidationError('Conflicto de interés: no puede usar el correo del empleado que registra.')
        return email

    def clean_fecha_nacimiento(self):
        nac = self.cleaned_data['fecha_nacimiento']
        ref = hoy(self.config)
        if nac >= ref:
            raise forms.ValidationError('La fecha de nacimiento no puede ser futura.')
        if nac.year < 1900:
            raise forms.ValidationError('Fecha de nacimiento no válida.')
        if not self.config.modo_pruebas:
            edad = calcular_edad(nac, ref)
            if edad < self.config.edad_minima:
                raise forms.ValidationError(f'El cliente debe ser mayor de {self.config.edad_minima} años.')
            dni = self.cleaned_data.get('dni', '')
            empresa = len(dni) == 11 and dni.startswith('20')
            if not empresa and edad > self.config.edad_maxima:
                raise forms.ValidationError(f'La edad máxima permitida es {self.config.edad_maxima} años.')
        return nac

    def clean(self):
        data = super().clean()
        dni = data.get('dni')
        dv = (data.get('digito_verificador') or '').strip()
        if dni and len(dni) == 11 and dni.startswith('20'):
            for campo in ('razon_social','dni_representante'):
                if not data.get(campo):
                    self.add_error(campo, 'Obligatorio para un cliente persona jurídica.')
        elif data.get('razon_social') or data.get('dni_representante'):
            self.add_error('razon_social', 'Los datos de representación corresponden a una persona jurídica.')
        if dni and dv and len(dni) == 8:
            try:
                data['digito_verificador'] = validar_digito_verificador_dni(dni, dv)
            except forms.ValidationError as e:
                self.add_error('digito_verificador', e)
        return data


class PrestamoForm(BootstrapMixin, forms.Form):
    dni = forms.CharField(label='DNI o RUC del cliente', max_length=11)
    monto = forms.DecimalField(label='Monto (S/)', max_digits=12, decimal_places=2)
    plazo_meses = forms.IntegerField(label='Plazo (meses)')
    fecha_prestamo = forms.DateField(
        label='Fecha del préstamo (modo pruebas)', required=False,
        widget=forms.DateInput(attrs={'type': 'date'}),
        help_text='Opcional en modo pruebas: si la deja vacía, se usará la fecha actual del sistema al firmar.',
    )
    tyc = forms.BooleanField(label='El cliente leyó y acepta los Términos y Condiciones', required=True)

    def __init__(self, *args, usuario=None, **kwargs):
        super().__init__(*args, **kwargs)
        self.usuario = usuario
        self.config = Configuracion.obtener()
        c = self.config
        self.fields['monto'].min_value = c.monto_minimo_vigente
        self.fields['monto'].widget.attrs.update({'min': c.monto_minimo_vigente, 'step': '0.01'})
        self.fields['plazo_meses'].widget.attrs.update({'min': c.plazo_minimo, 'max': c.plazo_maximo})
        if not c.modo_pruebas:
            del self.fields['fecha_prestamo']
        self._estilizar()

    def clean_dni(self):
        dni = documento_canonico(self.cleaned_data['dni'])
        try:
            cliente = Cliente.objects.select_related('agencia').get(dni=dni)
        except Cliente.DoesNotExist:
            raise forms.ValidationError('No existe un cliente con ese DNI. Regístrelo primero.')
        u = self.usuario
        if u and not u.es_admin and cliente.agencia_id != u.agencia_id:
            raise forms.ValidationError(
                f'El cliente pertenece a la agencia {cliente.agencia}. Solo esa agencia puede otorgarle préstamos.'
            )
        if u and u.email and cliente.email and u.email.lower() == cliente.email.lower():
            raise forms.ValidationError('Conflicto de interés: un empleado no puede registrarse préstamos a sí mismo.')
        if cliente.cupo_disponible <= 0:
            raise forms.ValidationError('El cliente agotó su cupo de S/ 10 000.')
        if not self.config.modo_pruebas and cliente.prestamos.filter(fecha_judicial__isnull=False).exists():
            raise forms.ValidationError(
                'Cliente bloqueado por antecedente de proceso judicial en la empresa.'
            )
        self.cliente = cliente
        return dni

    def clean_monto(self):
        monto = self.cleaned_data['monto']
        c = self.config
        if monto < c.monto_minimo_vigente:
            raise forms.ValidationError(f'El monto mínimo es S/ {c.monto_minimo_vigente}.')
        if c.monto_maximo and not c.modo_pruebas and monto > c.monto_maximo:
            raise forms.ValidationError(f'El monto máximo es S/ {c.monto_maximo}.')
        return monto

    def clean_plazo_meses(self):
        plazo = self.cleaned_data['plazo_meses']
        c = self.config
        if not (c.plazo_minimo <= plazo <= c.plazo_maximo):
            raise forms.ValidationError(f'El plazo debe estar entre {c.plazo_minimo} y {c.plazo_maximo} meses.')
        return plazo

    def clean_fecha_prestamo(self):
        f = self.cleaned_data.get('fecha_prestamo')
        if f and f > hoy(self.config):
            raise forms.ValidationError('La fecha del préstamo no puede ser futura.')
        if f and f.year < 1990:
            raise forms.ValidationError('Fecha demasiado antigua.')
        return f

    def clean(self):
        data = super().clean()
        plazo = data.get('plazo_meses')
        cliente = getattr(self, 'cliente', None)
        if cliente and data.get('monto') and data['monto'] > cliente.cupo_disponible:
            self.add_error('monto', f'Cupo disponible: S/ {cliente.cupo_disponible:,.2f}.')
        if cliente and not cliente.empresa and plazo and not self.config.modo_pruebas:
            edad_actual = calcular_edad(cliente.fecha_nacimiento, hoy(self.config))
            edad_al_vencimiento = edad_actual + (plazo / 12.0)
            if edad_actual < self.config.edad_minima:
                self.add_error('dni', f'El cliente tiene {edad_actual} años (mínimo {self.config.edad_minima}).')
            elif edad_al_vencimiento > self.config.edad_maxima:
                self.add_error(
                    'plazo_meses',
                    f'La edad del cliente al finalizar el plazo ({edad_al_vencimiento:.1f} años) '
                    f'supera el límite máximo de {self.config.edad_maxima} años.',
                )
        return data


class PagoForm(BootstrapMixin, forms.Form):
    prepago = forms.BooleanField(required=False, label='Prepago a capital con reducción de plazo')
    aviso_android = forms.IntegerField(required=False, min_value=1)
    monto = forms.DecimalField(label='Monto a pagar (S/)', max_digits=12, decimal_places=2,
                               min_value=Decimal('0.01'))
    medio = forms.ChoiceField(label='Medio de pago', choices=Pago.MEDIOS)
    monto_recibido = forms.DecimalField(label='Efectivo recibido (S/)', max_digits=12, decimal_places=2,
                                        required=False)
    numero_operacion = forms.CharField(label='N° de operación', max_length=30, required=False)
    banco = forms.ChoiceField(label='Entidad financiera / Banco', choices=BANCOS_PERU, required=False)
    captura = forms.ImageField(label='Captura del pago (opcional)', required=False)

    def __init__(self, *args, total_adeudado=None, usuario=None, **kwargs):
        super().__init__(*args, **kwargs)
        self.total_adeudado = total_adeudado
        self.usuario = usuario
        self.config = Configuracion.obtener()
        self.fields['monto'].widget.attrs['step'] = '0.01'
        self.fields['monto_recibido'].widget.attrs['step'] = '0.01'
        self._estilizar()

    def clean_numero_operacion(self):
        return ''.join(self.cleaned_data['numero_operacion'].split())

    def clean_captura(self):
        return validar_y_normalizar_imagen(self.cleaned_data.get('captura'), max_ancho=1200)

    def clean(self):
        data = super().clean()
        medio, monto = data.get('medio'), data.get('monto')
        if monto and self.total_adeudado is not None and monto > self.total_adeudado:
            self.add_error('monto', f'Excede la deuda total (S/ {self.total_adeudado}).')
        if medio == Pago.EFECTIVO:
            if self.usuario and not self.usuario.agencia_id and not self.config.modo_pruebas:
                self.add_error('medio', 'Para cobrar efectivo físico en ventanilla, el usuario debe tener una agencia asignada.')
            rec = data.get('monto_recibido')
            if rec is not None and monto:
                if rec < monto:
                    self.add_error('monto_recibido', 'El efectivo recibido es menor al monto.')
                elif (rec - monto) > MAX_VUELTO_EFECTIVO:
                    self.add_error(
                        'monto_recibido',
                        f'El vuelto (S/ {rec - monto:,.2f}) supera la mayor denominación en efectivo (S/ {MAX_VUELTO_EFECTIVO}). Verifique el monto digitado.',
                    )
        elif medio == Pago.YAPE:
            from .yape import puente_habilitado
            if puente_habilitado() and (
                    not data.get('aviso_android') or self.data.get('verificado_yape') != 'si'):
                self.add_error('aviso_android', 'Debe recibir y verificar el aviso de Yape antes de confirmar.')
            if not (self.config.yape_numero and self.config.yape_titular):
                self.add_error('medio', 'La empresa aún no ha configurado su número y titular de Yape.')
            op = data.get('numero_operacion') or ''
            try:
                data['numero_operacion'] = validar_operacion_yape(op)
            except forms.ValidationError as e:
                self.add_error('numero_operacion', e)
        elif medio == Pago.TRANSFERENCIA:
            op = data.get('numero_operacion') or ''
            try:
                data['numero_operacion'] = validar_operacion_transferencia(op)
            except forms.ValidationError as e:
                self.add_error('numero_operacion', e)
            if not (data.get('banco') or '').strip():
                self.add_error('banco', 'Seleccione el banco de la transferencia.')
        return data


class MotivoForm(BootstrapMixin, forms.Form):
    motivo = forms.CharField(
        label='Motivo sustentado',
        min_length=10,
        widget=forms.Textarea(attrs={'rows': 3, 'placeholder': 'Describa detalladamente el motivo (mínimo 10 caracteres)...'}),
        help_text='Obligatorio: ingrese al menos 10 caracteres.',
    )

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self._estilizar()


class ModoPruebasForm(BootstrapMixin, forms.ModelForm):
    class Meta:
        model = Configuracion
        fields = ['modo_pruebas', 'fecha_simulada']
        labels = {
            'modo_pruebas': 'Activar Modo Pruebas (habilita préstamos desde S/ 1 y fechas pasadas)',
            'fecha_simulada': 'Fecha simulada del sistema',
        }
        help_texts = {
            'fecha_simulada': 'Déjela vacía para usar la fecha real de hoy.',
        }
        widgets = {'fecha_simulada': forms.DateInput(attrs={'type': 'date'}, format='%Y-%m-%d')}

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self._estilizar()


class FirmaForm(BootstrapMixin, forms.Form):
    firma = forms.ImageField(label='Subir imagen de firma (PNG/JPG, fondo blanco)', required=False)
    firma_base64 = forms.CharField(widget=forms.HiddenInput(), required=False)

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self._estilizar()

    def clean(self):
        data = super().clean()
        archivo = data.get('firma')
        b64 = (data.get('firma_base64') or '').strip()
        if archivo:
            data['archivo_final'] = validar_y_normalizar_imagen(archivo, max_ancho=600)
        elif b64:
            if not b64.startswith('data:image/png;base64,'):
                raise forms.ValidationError('Formato de firma dibujada inválido.')
            try:
                raw = base64.b64decode(b64.split(',', 1)[1], validate=True)
            except Exception:
                raise forms.ValidationError('No se pudo decodificar el trazo de la firma.')
            buf = io.BytesIO(raw)
            en_mem = InMemoryUploadedFile(buf, 'ImageField', 'firma_digital.png', 'image/png', len(raw), None)
            data['archivo_final'] = validar_y_normalizar_imagen(en_mem, max_ancho=600)
        else:
            raise forms.ValidationError('Dibuje su firma en el recuadro o seleccione una imagen PNG/JPG.')
        return data


class BuscarForm(BootstrapMixin, forms.Form):
    ESTADOS = [
        ('', 'Vigentes del mes + morosos'),
        ('MOROSO', 'Solo morosos'),
        ('ACTIVO', 'Todos los vigentes'),
        ('PENDIENTE', 'Contratos pendientes de firma del cliente'),
        ('DESEMBOLSO', 'Pendientes de desembolso'),
        ('PAGADO', 'Pagados'),
        ('JUDICIAL', 'Judiciales'),
        ('RECHAZADO', 'Rechazados'),
        ('TODOS', 'Todos'),
    ]
    q = forms.CharField(label='Buscar', required=False,
                        widget=forms.TextInput(attrs={'placeholder': 'DNI, nombre o código'}))
    estado = forms.ChoiceField(choices=ESTADOS, required=False)
    agencia = forms.ModelChoiceField(queryset=Agencia.objects.all(), required=False,
                                     empty_label='Mi agencia')

    def __init__(self, *args, usuario=None, **kwargs):
        super().__init__(*args, **kwargs)
        if usuario and usuario.es_admin:
            self.fields['agencia'].empty_label = 'Todas las agencias'
        self._estilizar()


class UsuarioSedeForm(BootstrapMixin, forms.ModelForm):
    password = forms.CharField(
        label='Contraseña', required=False,
        widget=forms.PasswordInput(attrs={'autocomplete': 'new-password'}),
        help_text='Obligatoria al crear. Al editar, déjela en blanco para mantener la actual.',
    )

    class Meta:
        model = Usuario
        fields = ['username', 'first_name', 'last_name', 'email', 'rol', 'agencia', 'is_active']
        labels = {
            'username': 'Usuario (login)',
            'first_name': 'Nombres',
            'last_name': 'Apellidos',
            'email': 'Correo electrónico',
            'is_active': 'Usuario activo',
        }

    def __init__(self, *args, editor=None, **kwargs):
        super().__init__(*args, **kwargs)
        self.editor = editor
        self.fields['first_name'].required = True
        self.fields['last_name'].required = True
        self.fields['email'].required = False
        self.fields['agencia'].empty_label = 'Seleccione agencia (obligatoria para Gerente/Cajero)...'
        if not self.instance.pk:
            self.fields['password'].required = True
            self.fields['password'].help_text = 'Mínimo 6 caracteres.'
        else:
            self.fields['password'].label = 'Nueva contraseña'
            self.fields['password'].help_text = 'Déjela en blanco para mantener la contraseña actual.'
        self._estilizar()

    def clean(self):
        data = super().clean()
        rol = data.get('rol')
        agencia = data.get('agencia')
        activo = data.get('is_active', True)
        if rol in (Usuario.GERENTE, Usuario.CAJERO) and not agencia:
            self.add_error('agencia', 'Los gerentes y cajeros deben tener una agencia asignada.')
        if self.instance.pk:
            if self.editor and self.instance.pk == self.editor.pk:
                if not activo:
                    self.add_error('is_active', 'No puede desactivar su propia cuenta.')
                if rol != Usuario.ADMIN:
                    self.add_error('rol', 'No puede quitarse a sí mismo el rol de Administrador.')
            if self.instance.rol == Usuario.ADMIN and (not activo or rol != Usuario.ADMIN):
                otros_admins = Usuario.objects.filter(rol=Usuario.ADMIN, is_active=True).exclude(pk=self.instance.pk)
                if not otros_admins.exists():
                    self.add_error('rol', 'El sistema debe conservar al menos un Administrador activo.')
        pw = data.get('password')
        if pw and len(pw) < 6:
            self.add_error('password', 'La contraseña debe tener al menos 6 caracteres.')
        return data


class ConfiguracionEmpresaForm(BootstrapMixin, forms.ModelForm):
    class Meta:
        model = Configuracion
        fields = [
            'nombre_empresa', 'razon_social', 'ruc', 'direccion_empresa',
            'tea', 'mora_diaria', 'monto_minimo', 'monto_maximo',
            'plazo_minimo', 'plazo_maximo', 'dias_entre_cuotas',
            'edad_minima', 'edad_maxima', 'dias_para_judicial', 'dias_aviso_previo',
            'yape_numero', 'yape_titular', 'yape_qr', 'cuentas_bancarias',
            'terminos_condiciones',
        ]
        labels = {'nombre_empresa': 'Nombre comercial'}
        widgets = {
            'cuentas_bancarias': forms.Textarea(attrs={'rows': 3}),
            'terminos_condiciones': forms.Textarea(attrs={'rows': 6}),
        }

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self._estilizar()

    def clean_ruc(self):
        return validar_ruc_sunat(self.cleaned_data['ruc'])

    def clean_yape_numero(self):
        num = (self.cleaned_data.get('yape_numero') or '').strip()
        if num:
            return validar_celular_peru(num)
        return num

    def clean_yape_qr(self):
        qr = self.cleaned_data.get('yape_qr')
        if qr and hasattr(qr, 'content_type'):
            return validar_y_normalizar_imagen(qr, max_ancho=800)
        return qr

    def clean_tea(self):
        tea = self.cleaned_data['tea']
        if not (Decimal('0.01') <= tea <= Decimal('120.00')):
            raise forms.ValidationError('La TEA debe estar entre 0.01% y 120%.')
        return tea

    def clean_mora_diaria(self):
        mora = self.cleaned_data['mora_diaria']
        if not (Decimal('0.01') <= mora <= Decimal('10.00')):
            raise forms.ValidationError('La mora diaria debe estar entre 0.01% y 10%.')
        return mora

    def clean(self):
        data = super().clean()
        m_min, m_max = data.get('monto_minimo'), data.get('monto_maximo')
        if m_min is not None and m_min <= 0:
            self.add_error('monto_minimo', 'El monto mínimo debe ser mayor a cero.')
        if m_min and m_max and m_max < m_min:
            self.add_error('monto_maximo', 'El monto máximo no puede ser menor al monto mínimo.')
        p_min, p_max = data.get('plazo_minimo'), data.get('plazo_maximo')
        if p_min and p_max and (p_min < 1 or p_max < p_min or p_max > 120):
            self.add_error('plazo_maximo', 'Rango de plazos inválido (mínimo >= 1 y máximo <= 120 meses).')
        e_min, e_max = data.get('edad_minima'), data.get('edad_maxima')
        if e_min and e_max and (e_min < 18 or e_max <= e_min or e_max > 100):
            self.add_error('edad_maxima', 'Rango de edad inválido (18 a 100 años).')
        y_num = (data.get('yape_numero') or '').strip()
        y_tit = (data.get('yape_titular') or '').strip()
        if y_num and not y_tit:
            self.add_error('yape_titular', 'Indique el nombre del titular de la cuenta Yape.')
        elif y_tit and not y_num:
            self.add_error('yape_numero', 'Indique el número celular de 9 dígitos asociado a Yape.')
        return data

