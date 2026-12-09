/*
 * JavaScript base de MedicamentosCuba.
 * Únicamente controla la apertura del menú lateral responsive de los paneles.
 * La autorización y la navegación se resuelven en Django, nunca aquí.
 */
document.addEventListener("DOMContentLoaded", function () {
    const toggle = document.querySelector("[data-sidebar-toggle]");
    const sidebar = document.querySelector("[data-sidebar]");
    const backdrop = document.querySelector("[data-sidebar-backdrop]");
    if (!toggle || !sidebar || !backdrop) {
        return;
    }

    function setSidebar(open) {
        sidebar.classList.toggle("is-open", open);
        backdrop.classList.toggle("is-visible", open);
        toggle.setAttribute("aria-expanded", String(open));
        toggle.setAttribute("aria-label", open ? "Cerrar menú de navegación" : "Abrir menú de navegación");
    }

    toggle.addEventListener("click", function () {
        setSidebar(!sidebar.classList.contains("is-open"));
    });

    backdrop.addEventListener("click", function () {
        setSidebar(false);
    });

    document.addEventListener("keydown", function (event) {
        if (event.key === "Escape" && sidebar.classList.contains("is-open")) {
            setSidebar(false);
            toggle.focus();
        }
    });
});

/*
 * Selector dependiente de provincia y municipio en los buscadores públicos.
 * El servidor siempre entrega el selector correcto según la provincia elegida
 * (con o sin JavaScript); este script solo mejora la experiencia cargando los
 * municipios por AJAX al cambiar de provincia, sin recargar la página.
 * La coherencia territorial se vuelve a validar en el servidor siempre.
 */
document.addEventListener("DOMContentLoaded", function () {
    const provincia = document.querySelector("[data-filtro-provincia]");
    const municipio = document.querySelector("[data-filtro-municipio]");
    const endpoint = municipio ? municipio.dataset.endpointMunicipios : null;
    const contenedorCargando = document.querySelector(".search-form__cargando");
    const contenedorError = document.querySelector(".search-form__error");
    const marcador = municipio
        ? municipio.querySelector('option[value=""]')
        : null;

    if (!provincia || !municipio || !endpoint) {
        return;
    }

    function mostrarCargando(mostrar) {
        if (contenedorCargando) {
            contenedorCargando.hidden = !mostrar;
        }
    }

    function mostrarError(mostrar) {
        if (contenedorError) {
            contenedorError.hidden = !mostrar;
        }
    }

    function ponerMarcador(texto) {
        if (marcador) {
            marcador.textContent = texto;
        }
    }

    function habilitarMunicipio(habilitado) {
        municipio.disabled = !habilitado;
    }

    function vaciarMunicipios() {
        while (municipio.options.length > 1) {
            municipio.remove(1);
        }
    }

    function poblarMunicipios(lista, seleccionDeseada) {
        vaciarMunicipios();
        let restaurada = false;
        lista.forEach(function (item) {
            const opcion = document.createElement("option");
            opcion.value = item.id;
            opcion.textContent = item.nombre;
            if (
                seleccionDeseada &&
                String(item.id) === String(seleccionDeseada)
            ) {
                opcion.selected = true;
                restaurada = true;
            }
            municipio.add(opcion);
        });
        if (!restaurada) {
            municipio.value = "";
        }
    }

    function cargarMunicipios(idProvincia, seleccionDeseada) {
        mostrarCargando(true);
        mostrarError(false);
        habilitarMunicipio(false);
        vaciarMunicipios();

        fetch(`${endpoint}?provincia=${encodeURIComponent(idProvincia)}`)
            .then(function (respuesta) {
                if (!respuesta.ok) {
                    throw new Error("Respuesta del servidor no válida.");
                }
                return respuesta.json();
            })
            .then(function (datos) {
                mostrarCargando(false);
                if (!datos || !Array.isArray(datos.municipios)) {
                    throw new Error("Formato de datos inesperado.");
                }
                habilitarMunicipio(true);
                ponerMarcador("Todos los municipios");
                poblarMunicipios(datos.municipios, seleccionDeseada);
            })
            .catch(function () {
                // Fallo real de carga: aviso breve, selector deshabilitado y
                // sin opciones, para que nadie crea que puede elegir
                // municipios que no se han cargado. El formulario sin AJAX
                // sigue funcionando: al aplicar los filtros, el servidor
                // renderiza los municipios de la provincia elegida.
                mostrarCargando(false);
                mostrarError(true);
                habilitarMunicipio(false);
                vaciarMunicipios();
                municipio.value = "";
                ponerMarcador("Municipios no disponibles");
            });
    }

    provincia.addEventListener("change", function () {
        const seleccion = provincia.value.trim();
        if (!seleccion) {
            municipio.value = "";
            habilitarMunicipio(false);
            vaciarMunicipios();
            ponerMarcador("Selecciona una provincia");
            mostrarError(false);
            return;
        }
        // La selección anterior solo se conserva si pertenece a la nueva
        // provincia; en la práctica se limpia al cambiar de provincia.
        cargarMunicipios(seleccion, municipio.value);
    });

    // Al cargar la página con una provincia ya seleccionada (p. ej. tras una
    // búsqueda), sincronizar la lista y restaurar el municipio elegido si
    // pertenece a ella.
    if (provincia.value.trim()) {
        cargarMunicipios(provincia.value.trim(), municipio.value);
    }
});
