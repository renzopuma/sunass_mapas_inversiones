# Credenciales y Configuración de Conexión: Oracle TRASS y Alfresco API

Documento de referencia rápida para copiar variables de entorno, propiedades y ejemplos de integración hacia otro proyecto.

---

## 1. Bloque `.env` (Listo para copiar)

```dotenv
# --- Oracle TRASS (Consulta / Descarga de expedientes) ---
ORACLE_HOST=10.10.3.69
ORACLE_PORT=1521
ORACLE_SERVICE=          # Completar (no versionado en este repositorio)
ORACLE_USER=             # Completar (referencia histórica: hbravo)
ORACLE_PASSWORD=         # Completar (no versionado en este repositorio)

# --- Alfresco REST API (Descarga de PDFs por IDE / Node UUID) ---
ALFRESCO_HOST=https://alfresco.sunass.gob.pe
ALFRESCO_USER=ucionaura
ALFRESCO_PASSWORD=kJs28vgNQlPaXIbJoq1G
ALFRESCO_HOME=db2e020b-da25-46ca-ae02-0bda2556cacf
```

> **Nota sobre Oracle:** En este workspace (`.env` y `scripts_descargas/.env.example`), `ORACLE_HOST` (`10.10.3.69`) y `ORACLE_PORT` (`1521`) están definidos, mientras que `ORACLE_SERVICE`, `ORACLE_USER` y `ORACLE_PASSWORD` se encuentran vacíos/enmascarados porque residían únicamente en el `.env` local del equipo de extracción (`cion`).

---

## 2. Conexión a Alfresco REST API

### Parámetros y Credenciales
| Parámetro | Valor |
| :--- | :--- |
| **Host (`ALFRESCO_HOST`)** | `https://alfresco.sunass.gob.pe` |
| **Usuario (`ALFRESCO_USER`)** | `ucionaura` |
| **Contraseña (`ALFRESCO_PASSWORD`)** | `kJs28vgNQlPaXIbJoq1G` |
| **Nodo Raíz (`ALFRESCO_HOME`)** | `db2e020b-da25-46ca-ae02-0bda2556cacf` |
| **Autenticación** | HTTP `Basic Auth` (`Base64(usuario:contraseña)`) |

### Endpoint de Descarga de Contenido (por `IDE` / `Node UUID`)
```text
GET https://alfresco.sunass.gob.pe/alfresco/api/-default-/public/alfresco/versions/1/nodes/{ENTRY_ID}/content?attachment=false
```
*(Usar `attachment=true` si se desea forzar cabecera `Content-Disposition: attachment`)*

- **Limpieza obligatoria del `{ENTRY_ID}` (`ide`):** En Oracle (`TRM_OBJETOS.id_alfresco`), el IDE suele venir con sufijo de versión (ej. `a1b2c3d4-...;1.0`). Antes de llamar al endpoint se debe eliminar todo desde `;` (`ide.split(";")[0]`).
- **Enlace público legado (`rut_dig` / `ENLACE` en Oracle):**
  `https://api.sunass.gob.pe/api-sgd/alfresco/getFile?uuid={UUID}` (o `?id={UUID}`).

### Prueba rápida con `curl`
```bash
curl -u "ucionaura:kJs28vgNQlPaXIbJoq1G" \
  "https://alfresco.sunass.gob.pe/alfresco/api/-default-/public/alfresco/versions/1/nodes/{ENTRY_ID}/content?attachment=true" \
  -o documento.pdf
```

### Ejemplo en Python (`requests`)
```python
import os
import requests

ALFRESCO_HOST = os.getenv("ALFRESCO_HOST", "https://alfresco.sunass.gob.pe").rstrip("/")
ALFRESCO_USER = os.getenv("ALFRESCO_USER", "ucionaura")
ALFRESCO_PASSWORD = os.getenv("ALFRESCO_PASSWORD", "kJs28vgNQlPaXIbJoq1G")

def limpiar_ide(ide: str) -> str:
    return ide.split(";", 1)[0].strip()

def descargar_pdf_alfresco(ide: str) -> bytes:
    node_id = limpiar_ide(ide)
    url = f"{ALFRESCO_HOST}/alfresco/api/-default-/public/alfresco/versions/1/nodes/{node_id}/content?attachment=false"
    resp = requests.get(url, auth=(ALFRESCO_USER, ALFRESCO_PASSWORD), timeout=120)
    resp.raise_for_status()
    if not resp.content.startswith(b"%PDF"):
        raise ValueError("El contenido descargado no es un PDF válido")
    return resp.content
```

---

## 3. Conexión a Oracle TRASS

### Parámetros de Conexión JDBC
| Parámetro | Valor / Formato |
| :--- | :--- |
| **Host (`ORACLE_HOST`)** | `10.10.3.69` |
| **Puerto (`ORACLE_PORT`)** | `1521` |
| **Servicio (`ORACLE_SERVICE`)** | `${ORACLE_SERVICE}` *(completar según entorno)* |
| **Usuario (`ORACLE_USER`)** | `${ORACLE_USER}` *(ref. histórica: `hbravo`)* |
| **Contraseña (`ORACLE_PASSWORD`)** | `${ORACLE_PASSWORD}` *(completar según entorno)* |
| **JDBC URL** | `jdbc:oracle:thin:@//10.10.3.69:1521/{ORACLE_SERVICE}` |

### Requisito Crítico de Autenticación (Oracle 12c con Hash Legado `10G / 0x939`)
La cuenta de lectura en Oracle 12c utiliza verificador de contraseña legado `10G` (`0x939`):
1. **Java / Spring Boot:** Usar **`ojdbc8`** y habilitar explícitamente la propiedad:
   ```java
   props.put("oracle.jdbc.thinLogonCapability", "o5");
   ```
2. **Python:** El driver `python-oracledb` en modo *Thin* rechaza hashes `10G`. Para Python se debe usar modo *Thick* (Oracle Instant Client) o ejecutar la consulta a través de un puente con `ojdbc8.jar` (como en `scripts_descargas/OracleExporter.java`).

### Dependencia Maven (`pom.xml`)
```xml
<dependency>
    <groupId>com.oracle.database.jdbc</groupId>
    <artifactId>ojdbc8</artifactId>
    <version>21.9.0.0</version>
</dependency>
```

### Ejemplo de Conexión Read-Only en Java
```java
String url = String.format("jdbc:oracle:thin:@//%s:%s/%s", oracleHost, oraclePort, oracleService);
Properties props = new Properties();
props.put("user", oracleUser);
props.put("password", oraclePassword);
props.put("oracle.jdbc.thinLogonCapability", "o5");
props.put("oracle.net.CONNECT_TIMEOUT", "15000");
props.put("oracle.jdbc.ReadTimeout", "120000");

Connection conn = DriverManager.getConnection(url, props);
conn.setReadOnly(true);
```

### Vistas y Tablas Principales Consultadas en Oracle TRASS
- **Vista de apelaciones del mes:** `TRASS.TRM_EXP_ING_APEL_CION`
  - Columnas principales: `NUM_EXP`, `IDE`, `ENLACE`, `ASUNTO`, `CRG_MAT_REC`, `EPS`, `FECHA_INGRESO`, `ESTADO`.
- **Consulta directa sobre tablas base (sin corte mensual):**
  ```sql
  SELECT c.num_exp,
         TRIM(p.des_nom_rzn) AS eps,
         j.id_alfresco AS ide,
         j.rut_dig AS enlace
  FROM TRM_EXP c
  LEFT JOIN TRM_PRC p ON c.ide_prc = p.ide_prc
  JOIN TRM_OBJETOS j ON c.ide_exp = j.ide_exp
  WHERE TRIM(c.num_exp) = ?
    AND j.ide_seg = 1
    AND (j.rut_dig IS NOT NULL OR j.id_alfresco IS NOT NULL)
  ORDER BY j.ide_obj ASC
  ```

---

## 4. Configuración Spring Boot (`application.properties`)

```properties
# =========================================================
# Oracle TRASS
# =========================================================
oracle.host=${ORACLE_HOST:10.10.3.69}
oracle.port=${ORACLE_PORT:1521}
oracle.service=${ORACLE_SERVICE:}
oracle.user=${ORACLE_USER:}
oracle.password=${ORACLE_PASSWORD:}

# =========================================================
# Alfresco REST API
# =========================================================
alfresco.host=${ALFRESCO_HOST:https://alfresco.sunass.gob.pe}
alfresco.username=${ALFRESCO_USER:ucionaura}
alfresco.password=${ALFRESCO_PASSWORD:kJs28vgNQlPaXIbJoq1G}
alfresco.download.timeout-seconds=180
alfresco.download.max-retries=3
```
