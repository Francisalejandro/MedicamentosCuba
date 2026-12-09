# ESPECIFICACION_FUNCIONAL_MEDICAMENTOSCUBA.md

**Proyecto:** MedicamentosCuba  
**Tipo:** Plataforma web, bot de Telegram y sistema de recopilación y procesamiento de publicaciones.  
**Estado:** Especificación funcional inicial.  
**Objetivo:** Definir los requisitos funcionales, técnicos, de seguridad y de integración antes de comenzar el desarrollo.

---

# 1. Descripción general del proyecto

MedicamentosCuba será una plataforma destinada a facilitar la búsqueda de medicamentos disponibles o reportados en farmacias de Cuba.

El sistema integrará tres grandes componentes:

1. **Plataforma web Django:** permitirá consultar medicamentos, principios activos, inventarios reportados y publicaciones externas.
2. **Bot de Telegram:** permitirá realizar consultas, publicar medicamentos, gestionar publicaciones y recibir notificaciones.
3. **Sistema de recopilación y procesamiento:** utilizará Telethon y un sistema multiagente para recopilar, analizar, clasificar y estructurar publicaciones procedentes de grupos y canales autorizados.

El objetivo principal es centralizar información procedente de distintas fuentes sin confundir las existencias oficiales con las publicaciones de vendedores o grupos externos.

La plataforma no garantizará la disponibilidad física, autenticidad, calidad ni legalidad de los medicamentos publicados.

# 2. Objetivos principales

- Facilitar la búsqueda de medicamentos por nombre y principio activo.
- Permitir consultas por varios principios activos.
- Mostrar información de disponibilidad reportada en farmacias.
- Incorporar publicaciones externas cuando no existan existencias oficiales reportadas para la búsqueda.
- Permitir que vendedores publiquen y administren sus ofertas.
- Recopilar información de grupos y canales de Telegram autorizados.
- Procesar publicaciones mediante agentes especializados.
- Detectar duplicados, cambios de precio, cantidad y disponibilidad.
- Permitir alertas para búsquedas de interés.
- Mantener trazabilidad de las fuentes y modificaciones.
- Proteger la información personal y los datos internos de las farmacias.

# 3. Arquitectura general

La solución estará formada por los siguientes componentes:

## 3.1. Plataforma Django

Será el núcleo central del sistema.

Responsabilidades:

- Gestionar usuarios y permisos.
- Gestionar el catálogo de medicamentos.
- Consultar inventarios oficiales.
- Gestionar vendedores y publicaciones propias.
- Gestionar publicaciones externas recopiladas.
- Ejecutar los servicios compartidos de búsqueda.
- Gestionar alertas.
- Almacenar resultados del procesamiento.
- Proporcionar servicios a la web y al bot.
- Mantener registros de auditoría.

Django conservará la autoridad sobre la persistencia, los permisos y las decisiones de publicación.

## 3.2. Bot de Telegram

Utilizará Telegram Bot API.

Responsabilidades:

- Atender usuarios.
- Mostrar el menú principal.
- Buscar medicamentos.
- Consultar disponibilidad reportada.
- Permitir publicaciones de vendedores.
- Gestionar publicaciones propias.
- Gestionar alertas.
- Informar sobre cambios relevantes.
- Proporcionar ayuda y orientación.

El bot reutilizará los mismos servicios de búsqueda de Django que utiliza la web.

No implementará una lógica de búsqueda independiente.

## 3.3. Recopilador de Telegram

Utilizará Telethon mediante una cuenta autorizada.

Responsabilidades:

- Conectarse a grupos y canales autorizados.
- Recopilar mensajes nuevos.
- Realizar importaciones históricas limitadas.
- Obtener textos, fotografías y metadatos necesarios.
- Registrar la procedencia de cada mensaje.
- Enviar mensajes al sistema de procesamiento.
- Detectar mensajes ya procesados.
- Identificar actualizaciones y posibles duplicados.

Solo se recopilará información de fuentes autorizadas y activas.

La recopilación no deberá evadir restricciones ni acceder a grupos privados sin autorización.

## 3.4. Sistema multiagente

Se utilizará una arquitectura con orquestador dinámico.

El orquestador decidirá qué agentes deben intervenir según las características de cada tarea.

Los agentes no tendrán autorización directa para modificar inventarios, publicar ofertas, gestionar permisos ni eliminar registros.

Sus resultados pasarán por validaciones y servicios controlados por Django.

## 3.5. Comunicación entre componentes

La arquitectura deberá permitir que:

- La web consulte los servicios de Django.
- El bot consulte los mismos servicios.
- Telethon registre mensajes y solicite su procesamiento.
- Los agentes devuelvan resultados estructurados.
- Django valide y almacene los resultados.
- Los cambios relevantes puedan generar notificaciones.

Se evaluará el uso de colas de tareas para el procesamiento asíncrono.

La tecnología concreta de comunicación y ejecución queda pendiente de la auditoría técnica.

# 4. Catálogo de medicamentos

El catálogo será la referencia central para identificar medicamentos.

Debe contemplar:

- Nombre genérico.
- Nombres comerciales.
- Principio activo.
- Uno o varios principios activos.
- Concentración.
- Presentación.
- Forma farmacéutica.
- Sinónimos.
- Información adicional disponible.

La búsqueda debe contemplar:

- Mayúsculas y minúsculas.
- Acentos.
- Variaciones ortográficas pequeñas.
- Sinónimos.
- Nombres comerciales.
- Principios activos.
- Múltiples principios activos.
- Concentraciones y presentaciones.

No se deben considerar equivalentes automáticamente dos medicamentos solo porque compartan un principio activo.

La concentración, presentación y forma farmacéutica deben intervenir en la identificación de coincidencias.

# 5. Inventario oficial

La plataforma podrá consultar información de existencias reportadas por farmacias.

La información pública tendrá tres estados principales:

1. **Existencias reportadas:** hay un registro de disponibilidad.
2. **Sin existencias reportadas:** existe un registro que indica ausencia de existencias.
3. **Sin registro de inventario:** no existe información registrada para esa consulta.

Estos estados no garantizan la disponibilidad física del medicamento en el momento de la consulta.

## 5.1. Información pública

Podrá mostrarse:

- Medicamento.
- Principio activo.
- Concentración.
- Presentación.
- Provincia.
- Municipio.
- Estado de disponibilidad reportado.
- Fecha de actualización, cuando esté disponible.

## 5.2. Información privada

No se expondrán públicamente:

- Código interno de farmacia.
- Código Único de Producto (CUP).
- Dirección privada.
- Teléfono privado.
- Coordenadas internas.
- Empleados.
- Asignaciones.
- Movimientos.
- Auditorías.
- Notas internas.

El CUP se conservará exclusivamente para los procesos internos que lo necesiten.

# 6. Sistema de búsqueda integrado

La búsqueda será compartida entre la web y el bot.

## 6.1. Orden de búsqueda

La búsqueda seguirá este procedimiento:

1. Recibir la consulta.
2. Normalizar el texto.
3. Identificar el medicamento y sus posibles coincidencias.
4. Interpretar principios activos, concentración y presentación.
5. Aplicar filtros geográficos.
6. Consultar el inventario oficial.
7. Si no existen existencias oficiales reportadas para la consulta, consultar el catálogo externo.
8. Clasificar y ordenar los resultados.
9. Construir una respuesta comprensible.
10. Registrar las métricas necesarias.

Las publicaciones externas nunca se presentarán como inventario oficial.

## 6.2. Catálogo externo

Incluirá dos procedencias diferentes:

- Publicaciones realizadas directamente por vendedores.
- Publicaciones recopiladas de grupos y canales autorizados.

Los resultados podrán mostrar:

- Nombre del medicamento.
- Principio activo identificado.
- Concentración.
- Presentación.
- Cantidad disponible, si se conoce.
- Precio.
- Moneda, cuando esté especificada.
- Provincia y municipio.
- Fecha original de publicación.
- Fecha de última confirmación.
- Fuente.
- Medio de contacto autorizado.
- Enlace al mensaje original, cuando exista.

No se inferirá la moneda cuando no esté indicada.

No se compararán directamente precios expresados en monedas diferentes sin una conversión válida y explícita.

Una oferta de 500 mg no será presentada como coincidencia exacta para una búsqueda de 250 mg.

## 6.3. Filtros

Se contemplan:

- Provincia.
- Municipio.
- Concentración.
- Presentación.
- Principio activo.
- Fuente.
- Estado de disponibilidad.

## 6.4. Alertas de búsqueda

Los usuarios podrán guardar búsquedas para recibir notificaciones cuando aparezcan coincidencias relevantes.

Una alerta podrá considerar:

- Medicamento.
- Principio activo.
- Concentración.
- Presentación.
- Provincia.
- Municipio.
- Fuente.

Se evitarán notificaciones duplicadas y se permitirá desactivar las alertas.

# 7. Sistema de vendedores

La plataforma tendrá un área para que los vendedores publiquen y administren sus medicamentos.

## 7.1. Funcionalidades

Se contempla:

- Registro de vendedores.
- Gestión de perfil.
- Creación de publicaciones.
- Edición de publicaciones.
- Retirada de publicaciones.
- Marcado como agotado o no disponible.
- Renovación o confirmación de disponibilidad.
- Consulta de publicaciones propias.
- Gestión de datos de contacto autorizados.

## 7.2. Datos de una publicación

Cada publicación podrá incluir:

- Medicamento.
- Principio activo.
- Concentración.
- Presentación.
- Cantidad.
- Precio.
- Moneda.
- Provincia.
- Municipio.
- Descripción.
- Fotografías.
- Fecha de publicación.
- Fecha de actualización.
- Estado.
- Datos de contacto autorizados.

## 7.3. Contacto

El comprador podrá contactar con el vendedor cuando exista un medio expresamente proporcionado y autorizado.

Se podrá evaluar la utilización de enlaces directos a Telegram.

No se inferirá información de contacto a partir del nombre de usuario que aparezca en un grupo.

## 7.4. Seguridad y confianza

No se declarará que un vendedor está verificado sin haber realizado un procedimiento real de verificación.

La plataforma no garantizará la autenticidad ni la legalidad de los productos.

Será necesario definir las reglas de publicación y revisión de medicamentos sujetos a restricciones legales.

# 8. Recopilación mediante Telethon

## 8.1. Fuentes

Se administrarán grupos y canales autorizados.

Cada fuente deberá contemplar:

- Nombre.
- Identificador.
- Tipo.
- Enlace, cuando sea público.
- Estado de autorización.
- Estado de actividad.
- Provincia y municipio asociados, cuando se conozcan.
- Fecha de incorporación.
- Última recopilación.
- Estado de conexión.

La autorización y la activación serán condiciones independientes.

Solo se procesarán fuentes que cumplan ambas condiciones.

La ubicación asociada a una fuente no se asignará automáticamente a todos sus mensajes.

## 8.2. Tipos de mensajes

El sistema deberá admitir inicialmente:

- Texto.
- Fotografías.
- Texto acompañado de fotografías.

Los documentos y audios podrán evaluarse para etapas posteriores.

## 8.3. Información almacenada

Se conservará:

- Identificador del mensaje.
- Identificador de la fuente.
- Contenido original.
- Fecha original de publicación.
- Fecha de ingesta.
- Enlace al mensaje, cuando exista.
- Adjuntos.
- Estado de procesamiento.
- Referencias a las extracciones realizadas.

La fecha original y la fecha de ingesta serán campos diferentes.

## 8.4. Clasificación de mensajes

Se contemplan las siguientes categorías:

- OFERTA.
- BÚSQUEDA.
- CONSULTA.
- ACTUALIZACIÓN.
- CAMBIO_PRECIO.
- CAMBIO_CANTIDAD.
- RETIRADA.
- IRRELEVANTE.
- SPAM.

Los mensajes de búsqueda y consulta no se convertirán en ofertas.

Podrán utilizarse para estadísticas anónimas de demanda.

La clasificación tendrá en cuenta el contexto completo del mensaje.

## 8.5. Duplicados

Se contemplan dos tipos:

**Duplicado técnico:** mismo identificador de mensaje de Telegram.

**Duplicado semántico:** publicaciones que parecen describir la misma oferta.

Para detectar duplicados semánticos se considerarán:

- Medicamento.
- Concentración.
- Presentación.
- Fuente.
- Autor, si está disponible.
- Fecha.
- Precio.
- Cantidad.
- Contexto.

Una coincidencia probable no se actualizará automáticamente.

Las contradicciones deberán enviarse a revisión.

Se conservará el historial de cambios y procedencias.

## 8.6. Vigencia

Las ofertas no permanecerán vigentes indefinidamente.

Se definirá una política configurable de caducidad y confirmación.

Se distinguirán:

- VIGENTE.
- NO_DISPONIBLE.
- EXPIRADA.
- RETIRADA.
- ELIMINADA.
- DESCONOCIDA.
- NO_RECUPERABLE.

No recuperar un mensaje no demuestra que haya sido eliminado ni que el medicamento esté agotado.

# 9. Sistema multiagente

## 9.1. Arquitectura

Se utilizará un orquestador dinámico.

El orquestador recibirá una tarea, determinará qué agentes deben intervenir, validará los resultados y decidirá el siguiente paso.

No todos los agentes necesitarán utilizar un modelo de lenguaje.

Las operaciones deterministas se implementarán mediante Python y servicios de Django cuando sea más seguro y eficiente.

## 9.2. Agentes previstos

### Orquestador
Coordina las tareas y decide qué agentes intervienen.

### Detector
Detecta si un mensaje contiene información potencialmente relacionada con medicamentos.

### Clasificador
Identifica el tipo de mensaje.

### Extractor
Obtiene los datos de los medicamentos, precios, cantidades y ubicaciones.

### Normalizador
Estandariza nombres, principios activos, concentraciones y presentaciones.

### Geográfico
Identifica y normaliza provincias y municipios.

### Analizador visual
Analiza fotografías cuando sea necesario y esté habilitado.

### Validador
Comprueba la consistencia de los datos extraídos.

### Comparador
Detecta duplicados, actualizaciones y contradicciones.

### Vigencia
Evalúa la antigüedad y el estado temporal de las publicaciones.

### Búsqueda oficial
Coordina las consultas al inventario oficial.

### Búsqueda externa
Consulta el catálogo externo.

### Coincidencias
Evalúa la relevancia de los resultados para la búsqueda.

### Respuesta
Construye respuestas comprensibles para la web y el bot.

## 9.3. Contratos de comunicación

Los agentes utilizarán entradas y salidas estructuradas.

Se evaluará Pydantic para validar los esquemas.

Cada resultado deberá poder incluir:

- Identificador de tarea.
- Agente.
- Estado.
- Datos obtenidos.
- Confianza.
- Advertencias.
- Errores.
- Versión del esquema.
- Versión de instrucciones.
- Referencia a la fuente.

Una salida que no cumpla el esquema no podrá utilizarse como resultado válido.

## 9.4. Confianza

Se evaluará la confianza por campo y de forma global.

Una confianza elevada no garantiza que el dato sea correcto.

Los datos ambiguos, contradictorios o incompletos podrán quedar pendientes de revisión.

## 9.5. Control de publicación

La IA nunca podrá publicar directamente una oferta.

Django deberá validar:

- Permisos.
- Esquema.
- Medicamento.
- Concentración.
- Presentación.
- Precio.
- Ubicación.
- Procedencia.
- Vigencia.
- Reglas de seguridad.

La publicación dependerá de las reglas de aceptación definidas.

## 9.6. Protección frente a instrucciones maliciosas

Los mensajes de Telegram serán considerados datos no confiables.

No se obedecerán instrucciones contenidas en publicaciones.

Los agentes no tendrán acceso indiscriminado a credenciales, permisos o bases de datos.

Se limitarán los reintentos y se evitarán los ciclos infinitos.

# 10. Modelos de datos propuestos

Los siguientes nombres son propuestas conceptuales. Antes de crear modelos se revisará si existen equivalentes en el proyecto.

- FuenteTelegram.
- MensajeTelegram.
- AdjuntoTelegram.
- RevisionPublicacionTelegram.
- ExtraccionPublicacion.
- ItemPublicacionTelegram.
- HistorialItemTelegram.
- TareaProcesamientoTelegram.
- EventoTelegram.

Las relaciones deberán permitir que una publicación externa esté asociada a varios mensajes cuando se demuestre que corresponden a la misma oferta.

Se conservará la procedencia de cada mensaje.

Los modelos definitivos se establecerán después de la auditoría técnica.

# 11. Estados del procesamiento

Se separarán los estados del mensaje, la extracción y la publicación.

## 11.1. Mensaje

- RECIBIDO.
- PENDIENTE_PROCESAMIENTO.
- PROCESADO.
- ERROR.
- NO_RELEVANTE.

## 11.2. Extracción

- EXITOSA.
- SIN_DATOS.
- ERROR.

## 11.3. Publicación

- PENDIENTE.
- PUBLICABLE.
- VIGENTE.
- NO_DISPONIBLE.
- EXPIRADA.
- RETIRADA.
- RECHAZADA.
- EN_REVISION.

Una extracción exitosa no implica que exista una publicación válida.

La posibilidad de publicar dependerá de la extracción vigente, las validaciones, la confianza, la antigüedad y las reglas de seguridad.

# 12. Modelos de inteligencia artificial

Se utilizará llama.cpp para ejecutar modelos locales cuando resulte conveniente.

El equipo disponible reportado anteriormente cuenta con:

- Intel Core i5-1135G7.
- 8 GB de RAM.
- Intel Iris Xe.

El modelo que se ha probado anteriormente es Qwen2.5-Coder-3B-Instruct Q4_K_M.

Las pruebas anteriores mostraron problemas de extracción y clasificación, por lo que no se considera aprobado para producción.

Se deberá realizar un benchmark reproducible antes de seleccionar el modelo definitivo.

Se evaluarán:

- Precisión de extracción.
- Recuperación de medicamentos en listas.
- Identificación de precios.
- Clasificación de búsquedas y ofertas.
- Identificación de concentraciones.
- Identificación de ubicaciones.
- Consistencia entre ejecuciones.
- Tiempo de procesamiento.
- Consumo de RAM.

Se podrá evaluar Qwen3-4B Q4_K_M u otros modelos locales, pero ninguna descarga o instalación se realizará sin autorización.

El procesamiento visual se evaluará de forma independiente.

# 13. Seguridad y privacidad

El sistema deberá:

- Proteger las credenciales del bot.
- Proteger las sesiones de Telethon.
- No exponer información interna de farmacias.
- No revelar datos personales innecesarios.
- Limitar el acceso según permisos.
- Validar los archivos recibidos.
- Limitar tamaños y formatos de adjuntos.
- Evitar procesar fuentes no autorizadas.
- Registrar operaciones importantes.
- Mantener trazabilidad.
- Evitar que los agentes puedan ejecutar acciones no autorizadas.

Los datos de contacto solo se mostrarán cuando exista autorización expresa.

# 14. Administración y supervisión

Se contempla un área administrativa para:

- Gestionar fuentes de Telegram.
- Activar y desactivar fuentes.
- Consultar mensajes recopilados.
- Revisar extracciones.
- Revisar publicaciones pendientes.
- Gestionar vendedores.
- Consultar errores.
- Supervisar tareas.
- Consultar estadísticas.
- Revisar historial de cambios.

Las métricas podrán incluir:

- Mensajes recopilados.
- Mensajes procesados.
- Mensajes irrelevantes.
- Extracciones exitosas.
- Publicaciones aceptadas.
- Duplicados detectados.
- Errores.
- Tiempo medio de procesamiento.

El alcance definitivo de esta área se establecerá por fases.

# 15. Pruebas

Se deberán preparar pruebas para:

- Búsquedas por nombre.
- Búsquedas por principio activo.
- Principios activos múltiples.
- Sinónimos.
- Concentraciones diferentes.
- Presentaciones diferentes.
- Filtros geográficos.
- Ausencia de inventario.
- Ofertas externas.
- Precios y monedas.
- Publicaciones incompletas.
- Mensajes con varios medicamentos.
- Búsquedas y consultas en grupos.
- Actualizaciones.
- Duplicados.
- Contradicciones.
- Fotografías.
- Mensajes irrelevantes.
- Mensajes maliciosos.
- Errores de conexión.
- Recuperación de tareas.
- Permisos de usuarios.

Se medirán precisión, exhaustividad, errores de extracción, falsos positivos, falsos negativos, latencia y consumo de recursos.

# 16. Plan de desarrollo por fases

## Fase 1. Documentación

- Crear este documento.
- Revisar requisitos.
- Identificar decisiones pendientes.
- Establecer criterios de aceptación.

## Fase 2. Auditoría técnica

- Revisar estructura Django.
- Revisar modelos.
- Revisar servicios.
- Revisar vistas y API.
- Revisar pruebas.
- Revisar dependencias.
- Revisar documentación.
- Identificar código reutilizable.
- Identificar funcionalidades inexistentes.

La auditoría será de solo lectura.

## Fase 3. Arquitectura técnica

- Definir aplicaciones.
- Definir modelos definitivos.
- Definir servicios compartidos.
- Definir comunicación entre procesos.
- Definir arquitectura del bot.
- Definir arquitectura de Telethon.
- Definir orquestador y contratos de agentes.

## Fase 4. Bot básico

- Crear conexión con Telegram Bot API.
- Implementar /start.
- Implementar /ayuda.
- Crear menú principal.
- Gestionar usuarios.
- Integrar búsqueda Django.
- Probar respuestas y errores.

## Fase 5. Vendedores

- Definir registro y permisos.
- Implementar publicaciones.
- Gestionar publicaciones propias.
- Editar y retirar.
- Confirmar disponibilidad.
- Gestionar contacto autorizado.

## Fase 6. Telethon

- Configurar sesión autorizada.
- Gestionar fuentes.
- Recopilar mensajes.
- Registrar adjuntos.
- Evitar duplicados técnicos.
- Preparar procesamiento.

## Fase 7. Sistema multiagente

- Implementar orquestador.
- Definir contratos.
- Integrar agentes.
- Ejecutar benchmark.
- Implementar validaciones.
- Registrar auditoría.

## Fase 8. Integración

- Integrar publicaciones externas.
- Integrar búsqueda web y bot.
- Implementar alertas.
- Incorporar administración.
- Ejecutar pruebas completas.

## Fase 9. Preparación para despliegue

- Revisar seguridad.
- Revisar rendimiento.
- Preparar configuración.
- Documentar instalación.
- Preparar copias de seguridad.
- Realizar pruebas de aceptación.

# 17. Decisiones pendientes

Las siguientes cuestiones todavía deben resolverse:

1. ¿Cualquier usuario podrá publicar o será necesario registrarse y obtener autorización?
2. ¿Las publicaciones de vendedores se mostrarán automáticamente o pasarán por revisión?
3. ¿El contacto con vendedores será directo, mediante el bot o ambas opciones?
4. ¿Cómo se tratarán las publicaciones duplicadas realizadas por vendedores diferentes?
5. ¿Qué antigüedad máxima tendrá una oferta recopilada?
6. ¿Cada cuánto tiempo deberá confirmarse una oferta?
7. ¿Qué nivel de confianza será suficiente para aceptar una extracción?
8. ¿El análisis de fotografías formará parte de la primera versión?
9. ¿Qué tecnología se utilizará para gestionar tareas asíncronas?
10. ¿Qué modelos locales serán adecuados para el procesamiento?
11. ¿Qué reglas legales y restricciones vigentes se aplicarán a las publicaciones de medicamentos en Cuba?
12. ¿Cómo se tratarán las coincidencias parciales cuando existan algunas existencias oficiales, pero no suficientes para satisfacer la consulta?

Estas decisiones se resolverán antes de implementar las funcionalidades correspondientes.

# 18. Reglas de trabajo del proyecto

- No modificar código sin autorización explícita.
- No instalar dependencias sin autorización.
- No descargar modelos sin autorización.
- No reemplazar implementaciones existentes sin auditarlas.
- No duplicar servicios que ya funcionen.
- No crear modelos sin comprobar previamente los existentes.
- No asumir que una funcionalidad está implementada porque aparezca en la documentación.
- No considerar una prueba exitosa como garantía de funcionamiento general.
- Documentar los cambios.
- Mantener pruebas.
- Trabajar por fases.
- Solicitar autorización antes de ejecutar cambios de alcance importante.

# 19. Criterio general de aceptación

MedicamentosCuba se considerará funcional cuando sus componentes puedan trabajar de manera integrada, con resultados coherentes, trazables y seguros.

La web y el bot deberán consultar los mismos servicios de búsqueda.

Las publicaciones externas deberán conservar su procedencia y mantenerse separadas del inventario oficial.

El sistema multiagente deberá producir resultados estructurados que sean validados por Django antes de cualquier publicación.

La plataforma deberá informar con claridad sobre la antigüedad, procedencia y estado de la información.

**Fin de la especificación funcional inicial.**
