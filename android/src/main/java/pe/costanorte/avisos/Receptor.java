package pe.costanorte.avisos;

import android.app.Notification;
import android.content.ComponentName;
import android.content.SharedPreferences;
import android.service.notification.NotificationListenerService;
import android.service.notification.StatusBarNotification;
import java.net.URL;
import java.io.*;
import java.nio.charset.StandardCharsets;
import java.security.*;
import java.security.cert.CertificateFactory;
import java.util.Map;
import java.util.Locale;
import java.util.regex.*;
import java.util.concurrent.*;
import javax.net.ssl.*;
import org.json.JSONObject;

public class Receptor extends NotificationListenerService {
    private static final String YAPE = "com.bcp.innovacxion.yapeapp";
    private static final Pattern INGRESO = Pattern.compile("(?iu)([\\p{L}][\\p{L} *.’'-]{1,79}?)\\s+te\\s+(?:ha\\s+)?(?:yape[oó]|yapead[oa]|envi[oó]|envió|ha enviado|deposit[oó]|transfiri[oó])(?:\\s+un\\s+(?:pago|yapeo))?(?:\\s+(?:de|por))?\\s+S/\\.?\\s*(\\d+(?:[.,]\\d{1,2})?)(?![.,]\\d|\\d)");
    private static final Pattern MONTO = Pattern.compile("(?iu)S/\\.?\\s*(\\d+(?:[.,]\\d{1,2})?)(?![.,]\\d|\\d)");
    private static final Pattern INGRESO_ALTERNATIVO = Pattern.compile("(?iu)\\b(?:recibiste|recibido|pago recibido|transferencia recibida|te\\s+(?:ha\\s+)?(?:yapead[oa]|yape[oó]|envi[oó]|envió|deposit[oó]|transfiri[oó]))\\b");
    private ScheduledExecutorService cola;
    private void contar(String clave) {
        SharedPreferences p=getSharedPreferences("estadisticas",0);
        p.edit().putInt(clave,p.getInt(clave,0)+1).apply();
    }
    @Override public void onCreate(){
        super.onCreate();
        cola=Executors.newSingleThreadScheduledExecutor();
        cola.scheduleWithFixedDelay(this::enviarPendientes,2,15,TimeUnit.SECONDS);
    }
    @Override public void onDestroy(){cola.shutdownNow(); super.onDestroy();}
    @Override public void onListenerConnected(){
        super.onListenerConnected();
        getSharedPreferences("estadisticas",0).edit().putBoolean("receptor_conectado",true).apply();
        try {
            StatusBarNotification[] activos=getActiveNotifications();
            if(activos!=null) for(StatusBarNotification aviso:activos) procesar(aviso);
        }catch(SecurityException ignored){}
    }
    @Override public void onListenerDisconnected(){
        getSharedPreferences("estadisticas",0).edit().putBoolean("receptor_conectado",false).apply();
        super.onListenerDisconnected();
        requestRebind(new ComponentName(this,Receptor.class));
    }
    @Override public void onNotificationPosted(StatusBarNotification sbn){
        procesar(sbn);
    }
    private void procesar(StatusBarNotification sbn){
        if(!YAPE.equals(sbn.getPackageName())) return;
        contar("vistas");
        Notification n=sbn.getNotification();
        if((n.flags & Notification.FLAG_GROUP_SUMMARY)!=0) return;
        StringBuilder texto=new StringBuilder();
        CharSequence[] campos={n.extras.getCharSequence(Notification.EXTRA_TITLE),
            n.extras.getCharSequence(Notification.EXTRA_TEXT), n.extras.getCharSequence(Notification.EXTRA_BIG_TEXT),
            n.extras.getCharSequence(Notification.EXTRA_SUB_TEXT), n.extras.getCharSequence(Notification.EXTRA_SUMMARY_TEXT),
            n.extras.getCharSequence(Notification.EXTRA_INFO_TEXT)};
        for(CharSequence campo:campos) if(campo!=null) texto.append(campo).append('\n');
        CharSequence[] lineas=n.extras.getCharSequenceArray(Notification.EXTRA_TEXT_LINES);
        if(lineas!=null) for(CharSequence linea:lineas) if(linea!=null) texto.append(linea).append('\n');
        Matcher match=INGRESO.matcher(texto);
        boolean tieneNombre=match.find();
        if(!tieneNombre) {
            Matcher ingreso=INGRESO_ALTERNATIVO.matcher(texto);
            Matcher importe=MONTO.matcher(texto);
            if(!ingreso.find() || !importe.find()) { contar("no_reconocidas"); return; }
            match=importe;
        }
        try {
            String importe=tieneNombre ? match.group(2) : match.group(1);
            if(new java.math.BigDecimal(importe.replace(',','.')).compareTo(java.math.BigDecimal.ONE)!=0) {
                contar("otro_importe"); return;
            }
            if(!getSharedPreferences("puente",0).contains("config")) return;
            String nombre=tieneNombre ? match.group(1).trim() : "Pagador por verificar";
            long hora=n.when>0 ? n.when : sbn.getPostTime();
            String evento=huella(sbn.getKey()+"|"+hora+"|"+nombre);
            JSONObject aviso=new JSONObject().put("evento",evento).put("instante",hora)
                .put("centimos",100).put("pagador",nombre);
            String operacion=Operacion.extraer(texto.toString());
            if(!operacion.isEmpty()) aviso.put("numero_operacion",operacion);
            getSharedPreferences("pendientes",0).edit().putString(evento,aviso.toString()).apply();
            contar("reconocidas");
            cola.execute(this::enviarPendientes);
        }catch(Exception ignored){ /* Un aviso no reconocido nunca crea un cobro. */ }
    }
    static String huella(String valor) throws GeneralSecurityException {
        StringBuilder out=new StringBuilder();
        for(byte b:MessageDigest.getInstance("SHA-256").digest(valor.getBytes(StandardCharsets.UTF_8)))
            out.append(String.format(Locale.ROOT,"%02x",b & 255));
        return out.toString();
    }
    static void validar(JSONObject cfg) throws Exception {
        URL u=new URL(cfg.getString("url"));
        if(!"https".equals(u.getProtocol()) || u.getUserInfo()!=null || !"/android/yape/avisos/".equals(u.getPath())
           || cfg.getString("token").length()<32) throw new IOException();
        if(!cfg.optString("certificado","").isEmpty()) contexto(cfg);
    }
    private static SSLContext contexto(JSONObject cfg) throws Exception {
        KeyStore store=KeyStore.getInstance(KeyStore.getDefaultType());
        store.load(null,null);
        store.setCertificateEntry("pc",CertificateFactory.getInstance("X.509").generateCertificate(
                new ByteArrayInputStream(cfg.getString("certificado").getBytes(StandardCharsets.US_ASCII))));
        TrustManagerFactory tm=TrustManagerFactory.getInstance(TrustManagerFactory.getDefaultAlgorithm());
        tm.init(store);
        SSLContext ctx=SSLContext.getInstance("TLS");
        ctx.init(null,tm.getTrustManagers(),null);
        return ctx;
    }
    private void enviarPendientes() {
        SharedPreferences pendientes=getSharedPreferences("pendientes",0);
        for(Map.Entry<String,?> dato:pendientes.getAll().entrySet()){
            HttpsURLConnection con=null;
            try {
                JSONObject cfg=new JSONObject(getSharedPreferences("puente",0).getString("config",""));
                JSONObject aviso=new JSONObject((String)dato.getValue());
                if(System.currentTimeMillis()-aviso.getLong("instante")>86400000L){
                    pendientes.edit().remove(dato.getKey()).apply(); continue;
                }
                con=(HttpsURLConnection)new URL(cfg.getString("url")).openConnection();
                if(!cfg.optString("certificado","").isEmpty())
                    con.setSSLSocketFactory(contexto(cfg).getSocketFactory());
                con.setInstanceFollowRedirects(false);
                con.setConnectTimeout(4000); con.setReadTimeout(5000);
                con.setRequestMethod("POST"); con.setDoOutput(true);
                con.setRequestProperty("Content-Type","application/json");
                con.setRequestProperty("Authorization","Bearer "+cfg.getString("token"));
                try(OutputStream out=con.getOutputStream()){out.write(aviso.toString().getBytes(StandardCharsets.UTF_8));}
                int codigo=con.getResponseCode();
                if(codigo==200 || codigo==201) pendientes.edit().remove(dato.getKey()).apply();
                else return;
            }catch(Exception e){return;}finally{if(con!=null) con.disconnect();}
        }
    }
}
