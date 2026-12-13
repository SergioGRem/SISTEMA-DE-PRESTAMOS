package pe.costanorte.avisos;

import java.util.regex.Matcher;
import java.util.regex.Pattern;

final class Operacion {
    private static final Pattern ETIQUETA = Pattern.compile(
        "(?iu)\\b(?:n(?:[úu]mero|ro\\.?|\\.?[°º])\\s*(?:de\\s+)?)?operaci[oó]n\\s*[:#-]?\\s*([0-9]{6,12})(?![\\p{L}\\d-])");

    static String extraer(String texto) {
        Matcher m = ETIQUETA.matcher(texto);
        if (!m.find()) return "";
        String numero = m.group(1);
        if (m.find() || numero.matches("([0-9])\\1+")) return "";
        return numero;
    }
}
