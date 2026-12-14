package pe.costanorte.avisos;

import android.app.Activity;
import android.content.Intent;
import android.os.Bundle;
import android.provider.Settings;
import android.widget.*;
import java.io.InputStream;
import java.io.ByteArrayOutputStream;
import org.json.JSONObject;

public class Inicio extends Activity {
    private TextView estado;
    @Override public void onCreate(Bundle saved) {
        super.onCreate(saved);
        LinearLayout panel = new LinearLayout(this);
        panel.setOrientation(LinearLayout.VERTICAL);
        panel.setPadding(36, 48, 36, 24);
        setContentView(panel);
        TextView ayuda = new TextView(this);
        ayuda.setText("Con tu permiso, esta app detecta avisos de ingresos de S/ 1 de Yape. Envía al sistema vinculado el nombre, la hora y el número de operación si aparece en el aviso. El cajero revisa y confirma el movimiento.");
        panel.addView(ayuda);
        Button importar = new Button(this);
        importar.setText("1. Importar vinculación del sistema");
        importar.setOnClickListener(v -> startActivityForResult(new Intent(Intent.ACTION_OPEN_DOCUMENT)
                .addCategory(Intent.CATEGORY_OPENABLE).setType("*/*"), 1));
        panel.addView(importar);
        Button permiso = new Button(this);
        permiso.setText("2. Autorizar avisos en Android");
        permiso.setOnClickListener(v -> startActivity(new Intent(Settings.ACTION_NOTIFICATION_LISTENER_SETTINGS)));
        panel.addView(permiso);
        estado = new TextView(this);
        panel.addView(estado);
        Button parar = new Button(this);
        parar.setText("Desvincular y borrar pendientes");
        parar.setOnClickListener(v -> {
            getSharedPreferences("puente", MODE_PRIVATE).edit().clear().commit();
            getSharedPreferences("pendientes", MODE_PRIVATE).edit().clear().commit();
            getSharedPreferences("estadisticas", MODE_PRIVATE).edit().clear().commit();
            actualizar();
        });
        panel.addView(parar);
    }
    private void actualizar() {
        boolean permiso = getSystemService(android.app.NotificationManager.class)
            .isNotificationListenerAccessGranted(new android.content.ComponentName(this, Receptor.class));
        android.content.SharedPreferences stats=getSharedPreferences("estadisticas",MODE_PRIVATE);
        estado.setText((getSharedPreferences("puente",MODE_PRIVATE).contains("config") ? "Sistema vinculado" : "Falta vincular el sistema")
            + (permiso ? " · Permiso activo" : " · Falta permiso")
            + (stats.getBoolean("receptor_conectado",false) ? " · Receptor conectado" : " · Receptor desconectado")
            + "\nAvisos Yape vistos: " + stats.getInt("vistas",0)
            + " · Reconocidos: " + stats.getInt("reconocidas",0)
            + " · No reconocidos: " + stats.getInt("no_reconocidas",0)
            + "\nPendientes de envío: " + getSharedPreferences("pendientes",MODE_PRIVATE).getAll().size());
    }
    @Override public void onResume(){ super.onResume(); actualizar(); }
    @Override public void onActivityResult(int req,int result,Intent data){
        super.onActivityResult(req,result,data);
        if(req!=1 || result!=RESULT_OK || data==null) return;
        try(InputStream in=getContentResolver().openInputStream(data.getData())){
            ByteArrayOutputStream buf=new ByteArrayOutputStream();
            byte[] chunk=new byte[1024]; int n;
            while((n=in.read(chunk))!=-1){buf.write(chunk,0,n); if(buf.size()>8192) throw new Exception();}
            JSONObject cfg=new JSONObject(buf.toString("UTF-8"));
            Receptor.validar(cfg);
            getSharedPreferences("pendientes", MODE_PRIVATE).edit().clear().commit();
            getSharedPreferences("puente", MODE_PRIVATE).edit().putString("config",cfg.toString()).commit();
            actualizar();
        }catch(Exception e){Toast.makeText(this,"Archivo de vinculación inválido",Toast.LENGTH_LONG).show();}
    }
}
