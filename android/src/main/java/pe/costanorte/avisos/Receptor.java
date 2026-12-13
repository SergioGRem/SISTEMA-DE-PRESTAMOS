package pe.costanorte.avisos;

import android.app.Notification;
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
    private static final Pattern INGRESO = Pattern.compile("(?iu)([\\p{L}][\\p{L} *.’'-]{1,79}?)\\s+te\\s+(?:ha\\s+)?(?:yape[oó]|envi[oó]|envió|ha enviado)(?:\\s+un\\s+(?:pago|yapeo))?(?:\\s+(?:de|por))?\\s+S/\\.?\\s*(\\d+(?:[.,]\\d{1,2})?)(?![.,]\\d|\\d)");
    private ScheduledExecutorService cola;
    @Override public void onCreate(){
        super.onCreate();
        cola=Executors.newSingleThreadScheduledExecutor();
        cola.scheduleWithFixedDelay(this::enviarPendientes,2,15,TimeUnit.SECONDS);
    }
    @Override public void onDestroy(){cola.shutdownNow(); super.onDestroy();}
    @Override public void onNotificationPosted(StatusBarNotification sbn){
        if(!YAPE.equals(sbn.getPackageName()) || !getSharedPreferences("puente",0).contains("config")) return;
        Notification n=sbn.getNotification();
        if((n.flags & Notification.FLAG_GROUP_SUMMARY)!=0) return;
        String titulo=String.valueOf(n.extras.getCharSequence(Notification.EXTRA_TITLE,""));
        String cuerpo=String.valueOf(n.extras.getCharSequence(Notification.EXTRA_BIG_TEXT,
                n.extras.getCharSequence(Notification.EXTRA_TEXT,"")));
        Matcher match=INGRESO.matcher(cuerpo);
        if(!match.find()){match=INGRESO.matcher(titulo+" "+cuerpo); if(!match.find()) return;}
        try {
            if(new java.math.BigDecimal(match.group(2).replace(',','.')).compareTo(java.math.BigDecimal.ONE)!=0) return;
            String nombre=match.group(1).trim();
            long hora=n.when>0 ? n.when : sbn.getPostTime();
            String evento=huella(sbn.getKey()+"|"+hora+"|"+nombre);
            JSONObject aviso=new JSONObject().put("evento",evento).put("instante",hora)
                .put("centimos",100).put("pagador",nombre);
            String operacion=Operacion.extraer(titulo+"\n"+cuerpo);
            if(!operacion.isEmpty()) aviso.put("numero_operacion",operacion);
            getSharedPreferences("pendientes",0).edit().putString(evento,aviso.toString()).apply();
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
        contexto(cfg);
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
