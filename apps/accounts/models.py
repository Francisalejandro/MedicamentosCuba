from django.contrib.auth.models import AbstractUser
from django.contrib.auth.models import UserManager as DjangoUserManager
from django.core.exceptions import ValidationError
from django.db import models, transaction
from django.utils.translation import gettext_lazy as _


class UserManager(DjangoUserManager):
    """Manager de usuarios con correo obligatorio y roles protegidos.

    Se apoya en el manager de Django para no duplicar la lógica de creación de
    usuarios ni el almacenamiento seguro de contraseñas.

    Puntos de entrada recomendados:

    - ``create_citizen()`` / ``acreate_citizen()``: registro público. Fuerzan
      el rol ``citizen`` e ignoran cualquier intento de asignar privilegios.
    - ``create_user()`` / ``acreate_user()``: cuentas creadas por mecanismos
      autorizados (por ejemplo, un administrador o un comando de gestión).
    - ``create_superuser()`` / ``acreate_superuser()``: superusuarios técnicos,
      siempre con rol ``admin``.
    """

    def _create_user_object(self, username, email, password, **extra_fields):
        """Construye (sin guardar) un usuario validando y normalizando el correo.

        Es el punto único de creación usado por ``create_user``,
        ``create_superuser`` y sus variantes asíncronas, por lo que la
        validación no se duplica ni se puede omitir llamando a una variante
        concreta.

        ``_create_user_object()`` existe en Django 6.0.5 (comprobado en el
        código instalado) y es el método que Django introdujo para compartir la
        creación síncrona y asíncrona. Si se actualiza Django, conviene revisar
        que siga existiendo con la misma firma.
        """
        if not email:
            raise ValueError("El correo electrónico es obligatorio.")

        email = self.normalize_email(email).strip().lower()
        return super()._create_user_object(username, email, password, **extra_fields)

    def create_superuser(self, username, email=None, password=None, **extra_fields):
        """Crea un superusuario con rol de administrador por defecto."""
        extra_fields.setdefault("role", self.model.Role.ADMIN)
        return super().create_superuser(username, email, password, **extra_fields)

    async def acreate_superuser(
        self, username, email=None, password=None, **extra_fields
    ):
        """Versión asíncrona de ``create_superuser()``.

        Django no reutiliza ``create_superuser()`` en su variante asíncrona, por
        lo que es necesario repetir aquí la asignación del rol.
        """
        extra_fields.setdefault("role", self.model.Role.ADMIN)
        return await super().acreate_superuser(
            username, email, password, **extra_fields
        )

    def create_citizen(self, username, email=None, password=None, **extra_fields):
        """Crea una cuenta de ciudadano para el registro público.

        Fuerza ``role=citizen`` y desactiva los indicadores administrativos,
        aunque el llamador intente establecerlos. Es el único método que debe
        utilizar el futuro formulario de registro público.
        """
        extra_fields.update(
            role=self.model.Role.CITIZEN,
            is_staff=False,
            is_superuser=False,
            must_change_password=False,
        )
        return self.create_user(username, email, password, **extra_fields)

    async def acreate_citizen(
        self, username, email=None, password=None, **extra_fields
    ):
        """Versión asíncrona de ``create_citizen()``."""
        extra_fields.update(
            role=self.model.Role.CITIZEN,
            is_staff=False,
            is_superuser=False,
            must_change_password=False,
        )
        return await self.acreate_user(username, email, password, **extra_fields)


class User(AbstractUser):
    """Usuario de MedicamentosCuba.

    Hereda de ``AbstractUser`` los campos ``username``, ``first_name``,
    ``last_name``, ``is_staff``, ``is_active``, ``date_joined`` y los permisos;
    reemplaza ``email`` para hacerlo obligatorio y único.

    Separación entre rol y permisos
    -------------------------------
    - ``role`` es un dato organizativo: indica qué representa la cuenta
      (ciudadano, trabajador de farmacia o administrador).
    - ``is_staff`` es el permiso técnico que Django exige para entrar en
      ``/admin/``. Se activa al guardar una cuenta con rol ``admin`` y se
      desactiva para ciudadanos y trabajadores.
    - ``is_superuser`` omite todas las comprobaciones de permisos. Está
      reservado para tareas de mantenimiento y solo lo concede un superusuario.

    Un administrador de plataforma (``role=admin``) es ``is_staff=True`` pero
    **no** es superusuario: los módulos de gestión los autoriza
    ``PlatformAdminBackend`` y los permisos granulares adicionales siguen
    viniendo de grupos o permisos individuales. Los ciudadanos y trabajadores
    nunca obtienen acceso al panel de administración.
    """

    class Role(models.TextChoices):
        """Roles disponibles en la plataforma."""

        CITIZEN = "citizen", _("Ciudadano")
        PHARMACY_WORKER = "pharmacy_worker", _("Trabajador de farmacia")
        ADMIN = "admin", _("Administrador")

    email = models.EmailField(
        _("correo electrónico"),
        unique=True,
        error_messages={
            "unique": _("Ya existe una cuenta con este correo electrónico."),
        },
    )

    role = models.CharField(
        _("rol"),
        max_length=20,
        choices=Role.choices,
        default=Role.CITIZEN,
        help_text=_("Rol de la cuenta dentro de la plataforma."),
    )

    must_change_password = models.BooleanField(
        _("debe cambiar la contraseña"),
        default=False,
        help_text=_(
            "Indica que la cuenta se creó con una contraseña temporal y debe "
            "establecer una personal antes de usar la plataforma."
        ),
    )

    objects = UserManager()

    class Meta:
        verbose_name = _("usuario")
        verbose_name_plural = _("usuarios")
        ordering = ("username",)

    def clean(self):
        super().clean()
        self.email = self.normalize_email_address(self.email)
        self._validar_cambio_de_rol_con_asignacion_activa()

    def _validar_cambio_de_rol_con_asignacion_activa(self) -> None:
        """Impide cambiar el rol de un trabajador con asignación vigente.

        La regla se aplica en el flujo de modificación del usuario (por ejemplo,
        el formulario del panel de administración, que llama a ``full_clean``).
        El guardado directo se protege además con la señal de ``pharmacies``.
        """
        if self._state.adding or self.pk is None:
            return

        rol_anterior = (
            type(self)
            ._default_manager.filter(pk=self.pk)
            .values_list("role", flat=True)
            .first()
        )
        if rol_anterior is None or rol_anterior == self.role:
            return

        # Importación diferida: accounts no debe depender de pharmacies al
        # cargar sus modelos.
        from apps.pharmacies.models import AsignacionFarmacia

        if AsignacionFarmacia.objects.filter(
            trabajador_id=self.pk,
            fecha_fin__isnull=True,
        ).exists():
            raise ValidationError(
                {
                    "role": _(
                        "No se puede cambiar el rol mientras el trabajador tenga "
                        "una asignación activa. Cierre primero la asignación."
                    )
                }
            )

    def save(self, *args, **kwargs):
        self.email = self.normalize_email_address(self.email)

        permisos_previos = (self.role, self.is_staff)
        self._sync_administrative_flags()

        # Si se guarda solo un subconjunto de campos, incluir los que la
        # sincronización haya podido modificar para no dejar el rol y el acceso
        # al admin en estados contradictorios.
        update_fields = kwargs.get("update_fields")
        if update_fields is not None and (self.role, self.is_staff) != permisos_previos:
            kwargs["update_fields"] = set(update_fields) | {"role", "is_staff"}

        if self.pk is not None and not self.is_active:
            # La señal de pharmacies cierra las asignaciones activas en
            # ``pre_save``. Envolver el guardado en una transacción garantiza
            # que no quede una asignación cerrada si el usuario no se llega a
            # desactivar. Para trabajadores, el flujo recomendado es
            # ``apps.accounts.services.desactivar_trabajador()``.
            with transaction.atomic():
                return super().save(*args, **kwargs)

        return super().save(*args, **kwargs)

    def _sync_administrative_flags(self) -> None:
        """Alinea ``role``, ``is_staff`` e ``is_superuser`` antes de guardar.

        - Un superusuario es siempre administrador y conserva el acceso.
        - Un administrador de plataforma necesita ``is_staff`` para entrar al
          panel, pero no es superusuario.
        - Ciudadanos y trabajadores no reciben acceso al panel de Django.

        La sincronización se aplica también en ``asave()`` porque Django la
        implementa reutilizando ``save()``.
        """
        if self.is_superuser:
            self.role = self.Role.ADMIN
            self.is_staff = True
        elif self.role == self.Role.ADMIN:
            self.is_staff = True
        else:
            self.is_staff = False

    @staticmethod
    def normalize_email_address(email: str | None) -> str | None:
        """Normaliza el correo completo a minúsculas.

        Django solo normaliza el dominio; para que la unicidad no dependa de
        mayúsculas se normaliza también la parte local antes de guardar.
        """
        if not email:
            return email
        return email.strip().lower()

    @property
    def is_citizen(self) -> bool:
        """Indica si la cuenta tiene rol de ciudadano."""
        return self.role == self.Role.CITIZEN

    @property
    def is_pharmacy_worker(self) -> bool:
        """Indica si la cuenta tiene rol de trabajador de farmacia."""
        return self.role == self.Role.PHARMACY_WORKER

    @property
    def is_platform_admin(self) -> bool:
        """Indica si la cuenta tiene el rol organizativo de administrador.

        No implica ``is_superuser`` ni permisos sobre modelos; para comprobar
        el acceso real al panel debe usarse ``has_admin_access``.
        """
        return self.role == self.Role.ADMIN

    @property
    def has_admin_access(self) -> bool:
        """Indica si la cuenta puede iniciar sesión en el panel de administración.

        Django exige ``is_staff`` e ``is_active``. Los permisos sobre los
        módulos de gestión los concede ``PlatformAdminBackend``; los permisos
        granulares adicionales proceden de grupos y permisos individuales.
        """
        return self.is_active and self.is_staff
