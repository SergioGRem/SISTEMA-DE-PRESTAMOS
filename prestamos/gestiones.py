"""Seguimiento interno de atención, privacidad y cobranza por sede."""
from django import forms
from django.conf import settings
from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.core.mail import EmailMessage
from django.core.paginator import Paginator
from django.db import transaction
from django.http import Http404, HttpResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.utils import timezone
from django.views.decorators.http import require_POST
from xml.sax.saxutils import escape
from reportlab.platypus import Paragraph

from .auditoria import registrar_evento
from .forms import BootstrapMixin
from .models import Agencia, Configuracion, Gestion, Pago
from .pdf import _construir, _encabezado, _fecha, NORMAL, pdf_comprobante, pdf_cronograma
from .servicios import hoy


class Alta(BootstrapMixin, forms.ModelForm):
    class Meta:
        model = Gestion
        fields = ['tipo', 'agencia', 'referencia', 'detalle', 'vencimiento']
        labels = {'referencia': 'Referencia del solicitante o préstamo',
                  'detalle': 'Solicitud, pedido o compromiso y canal de atención',
                  'vencimiento': 'Fecha de seguimiento o límite verificada por el responsable'}
        widgets = {'vencimiento': forms.DateInput(attrs={'type': 'date'}),
                   'detalle': forms.Textarea(attrs={'rows': 4})}

    def __init__(self, usuario, *args, **kwargs):
        super().__init__(*args, **kwargs)
        if not usuario.es_admin:
            self.fields['agencia'].queryset = Agencia.objects.filter(pk=usuario.agencia_id)
            self.fields['agencia'].initial = usuario.agencia_id
            self.fields['agencia'].disabled = True
        self._estilizar()

    def clean_vencimiento(self):
        fecha = self.cleaned_data['vencimiento']
        if fecha < hoy():
            raise forms.ValidationError('El seguimiento no puede ser anterior al registro.')
        return fecha


def visibles(u):
    qs = Gestion.objects.select_related('agencia', 'usuario')
    if u.es_admin:
        return qs
    if not u.agencia_id:
        raise Http404
    qs = qs.filter(agencia_id=u.agencia_id)
    return qs if u.es_gerente else qs.filter(usuario=u)


@login_required
def libro(request):
    qs = visibles(request.user)
    form = Alta(request.user, request.POST if request.method == 'POST' else None)
    if form.is_valid():
        with transaction.atomic():
            g = form.save(commit=False)
            g.fecha, g.usuario = hoy(), request.user
            g.save()
            registrar_evento('GESTION_ALTA', entidad='Gestion', referencia=g.pk, request=request, agencia=g.agencia)
        messages.success(request, f'Registro AT-{g.pk:06d} guardado.')
        return redirect('gestiones')
    estado = request.GET.get('estado', 'abiertos')
    if estado == 'atendidos':
        qs = qs.filter(atendido__isnull=False)
    else:
        qs = qs.filter(atendido__isnull=True)
        if estado == 'vencidos':
            qs = qs.filter(vencimiento__lt=hoy())
    return render(request, 'prestamos/gestiones.html', {
        'form': form, 'estado': estado, 'pagina': Paginator(qs, 15).get_page(request.GET.get('page'))})


@login_required
def ficha(request, pk):
    if request.method == 'POST':
        if not (request.user.es_admin or request.user.es_gerente):
            raise Http404
        with transaction.atomic():
            g = get_object_or_404(visibles(request.user).select_for_update(), pk=pk)
            texto = request.POST.get('respuesta', '').strip()
            if g.atendido or not 10 <= len(texto) <= 1800:
                messages.error(request, 'Revise el estado y registre una respuesta de 10 a 1800 caracteres.')
            else:
                g.respuesta, g.atendido, g.responsable = texto, timezone.now(), request.user
                g.save()
                registrar_evento('GESTION_CIERRE', entidad='Gestion', referencia=g.pk, request=request, agencia=g.agencia)
                messages.success(request, 'Actuación registrada. No se envió ningún mensaje.')
        return redirect('gestiones')
    g = get_object_or_404(visibles(request.user), pk=pk)
    el = _encabezado(Configuracion.obtener(), f'{g.get_tipo_display()} · AT-{g.pk:06d}')
    for valor in (f'{g.agencia} · {_fecha(g.fecha)} · {g.usuario}', g.referencia, g.detalle,
                  f'Seguimiento {_fecha(g.vencimiento)}', g.respuesta or 'Pendiente',
                  f'{g.responsable} · {_fecha(g.atendido)}' if g.atendido else ''):
        el.append(Paragraph(escape(valor), NORMAL))
    return HttpResponse(_construir(el), content_type='application/pdf', headers={'Cache-Control': 'no-store'})


@login_required
@require_POST
def correo_demo(request, pk):
    from django.core.mail.backends.locmem import EmailBackend
    from .views import enlace_recibo, exigir_sede
    if not getattr(settings, 'YAPE_DEMO', False):
        raise Http404
    pago = get_object_or_404(Pago, pk=pk, anulado=False)
    exigir_sede(request.user, pago.agencia_id, pago.prestamo.agencia_id)
    email = EmailMessage('Préstamos Castillo · Documentos de pago', 'Se adjuntan la constancia de pago y el cronograma de cuotas.',
                         'demo@prestamoscastillo.invalid', ['cliente@example.invalid'], connection=EmailBackend())
    email.attach('constancia.pdf', pdf_comprobante(pago, enlace_recibo(request, pago)), 'application/pdf')
    email.attach('cronograma.pdf', pdf_cronograma(pago.prestamo), 'application/pdf')
    email.send()
    registrar_evento('CORREO_SIMULADO', entidad='Pago', referencia=pago.pk, request=request)
    messages.success(request, 'Correo preparado con dos documentos PDF. No se realizó ningún envío.')
    return redirect('comprobante', pk)
