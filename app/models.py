"""
Modelos de datos para la aplicación app.
Define el modelo de usuario personalizado (CustomUser), el modelo base de Cliente (Client),
el catálogo de Verticales de negocio (Vertical) con baja lógica, el libro de Transacciones
financieras (Transaction) y el motor contable de partida doble (PeriodoContable, PlanCuentas,
ReglaMapeoContable, Asiento y AsientoDetalle).
"""

from decimal import Decimal
import unicodedata
from django.conf import settings
from django.contrib.auth.models import AbstractUser, BaseUserManager
from django.core.exceptions import ValidationError
from django.core.validators import FileExtensionValidator, MinValueValidator
from django.db import models, transaction as db_transaction
from django.db.models import Q
from django.db.models.functions import Lower
from django.utils import timezone

MAX_PDF_SIZE_BYTES = 10 * 1024 * 1024  # 10 MB (10.485.760 bytes)


def validate_pdf_size(value):
    """
    Validador estricto que rechaza cualquier archivo PDF cuyo tamaño
    supere los 10 MB (10.485.760 bytes).
    """
    if value and hasattr(value, "size") and value.size > MAX_PDF_SIZE_BYTES:
        raise ValidationError(
            "El archivo PDF supera el límite máximo permitido de 10 MB (10.485.760 bytes)."
        )


class CustomUserManager(BaseUserManager):
    """
    Gestor de usuarios personalizado donde el correo electrónico es el único
    identificador para autenticación en lugar de un nombre de usuario.
    """

    def create_user(self, email, password=None, **extra_fields):
        """Crea y guarda un usuario con el correo electrónico y contraseña dados."""
        if not email:
            raise ValueError("El correo electrónico es obligatorio.")
        email = self.normalize_email(email).lower().strip()
        user = self.model(email=email, **extra_fields)
        user.set_password(password)
        user.save(using=self._db)
        return user

    def create_superuser(self, email, password=None, **extra_fields):
        """Crea y guarda un superusuario con el correo electrónico y contraseña dados."""
        extra_fields.setdefault("is_staff", True)
        extra_fields.setdefault("is_superuser", True)
        extra_fields.setdefault("is_active", True)

        if extra_fields.get("is_staff") is not True:
            raise ValueError("El superusuario debe tener is_staff=True.")
        if extra_fields.get("is_superuser") is not True:
            raise ValueError("El superusuario debe tener is_superuser=True.")

        return self.create_user(email, password, **extra_fields)


class CustomUser(AbstractUser):
    """
    Modelo de usuario personalizado que prescinde de `username` y utiliza
    `email` como identificador único de acceso.
    """

    username = None
    email = models.EmailField("correo electrónico", unique=True)

    USERNAME_FIELD = "email"
    REQUIRED_FIELDS = []

    objects = CustomUserManager()

    class Meta:
        verbose_name = "usuario"
        verbose_name_plural = "usuarios"
        ordering = ["email"]

    def clean(self):
        super().clean()
        if self.email:
            self.email = self.__class__.objects.normalize_email(self.email).lower().strip()

    def __str__(self):
        return self.email


class ClienteQuerySet(models.QuerySet):
    """QuerySet que mantiene compatibilidad entre `name` y `nombre_completo`."""

    def _translate_kwargs(self, kwargs):
        translated = {}
        for k, v in kwargs.items():
            if k == "name":
                translated["nombre_completo"] = v
            elif k.startswith("name__"):
                translated["nombre_completo__" + k[len("name__"):]] = v
            elif k == "phone":
                translated["telefono"] = v
            else:
                translated[k] = v
        return translated

    def filter(self, *args, **kwargs):
        return super().filter(*args, **self._translate_kwargs(kwargs))

    def get(self, *args, **kwargs):
        return super().get(*args, **self._translate_kwargs(kwargs))

    def create(self, **kwargs):
        return super().create(**self._translate_kwargs(kwargs))

    def order_by(self, *field_names):
        mapped = [
            "nombre_completo" if f == "name" else ("-nombre_completo" if f == "-name" else f)
            for f in field_names
        ]
        return super().order_by(*mapped)


class Cliente(models.Model):
    """
    Modelo de Cliente vinculado al usuario propietario de la cuenta.
    Incluye datos de contacto, sexo y documentación adjunta en formato PDF (máx. 10 MB).
    """

    class Sexo(models.TextChoices):
        MASCULINO = "M", "M"
        FEMENINO = "F", "F"
        OTRO = "Otro", "Otro"

    user = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.CASCADE,
        related_name="clientes",
        verbose_name="usuario",
    )
    nombre_completo = models.CharField("nombre completo", max_length=150)
    email = models.EmailField("correo electrónico", blank=True, default="")
    telefono = models.CharField("teléfono", max_length=50, blank=True, default="")
    sexo = models.CharField(
        "sexo",
        max_length=10,
        choices=Sexo.choices,
        default=Sexo.OTRO,
    )
    documentacion = models.FileField(
        "documentación PDF",
        upload_to="clientes/documentacion/",
        blank=True,
        null=True,
        validators=[
            FileExtensionValidator(
                allowed_extensions=["pdf"],
                message="Formato inválido: Solo se permiten archivos con extensión .pdf.",
            ),
            validate_pdf_size,
        ],
    )
    created_at = models.DateTimeField("fecha de alta", auto_now_add=True)

    objects = ClienteQuerySet.as_manager()

    class Meta:
        verbose_name = "cliente"
        verbose_name_plural = "clientes"
        ordering = ["nombre_completo", "-id"]
        constraints = [
            models.UniqueConstraint(
                fields=["user", "nombre_completo"],
                name="unique_client_name_per_user",
            )
        ]

    def __init__(self, *args, **kwargs):
        if "name" in kwargs and "nombre_completo" not in kwargs:
            kwargs["nombre_completo"] = kwargs.pop("name")
        if "phone" in kwargs and "telefono" not in kwargs:
            kwargs["telefono"] = kwargs.pop("phone")
        super().__init__(*args, **kwargs)

    @property
    def name(self):
        return self.nombre_completo

    @name.setter
    def name(self, value):
        self.nombre_completo = value

    @property
    def phone(self):
        return self.telefono

    @phone.setter
    def phone(self, value):
        self.telefono = value

    def __str__(self):
        return self.nombre_completo


# Alias para compatibilidad con referencias existentes a Client
Client = Cliente


def normalize_vertical_title_key(value):
    """
    Normaliza un título de vertical para comparaciones de unicidad:
    convierte a minúsculas, colapsa espacios extra y elimina diacríticos/tildes.
    """
    text = " ".join(str(value or "").strip().lower().split())
    return "".join(
        ch
        for ch in unicodedata.normalize("NFKD", text)
        if not unicodedata.combining(ch)
    )


class Vertical(models.Model):
    """
    Modelo de Vertical de negocio perteneciente a un usuario.
    Implementa baja lógica (is_active / deactivated_at) para preservar
    la integridad histórica de las transacciones asociadas.
    """

    user = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.CASCADE,
        related_name="verticals",
        verbose_name="usuario",
    )
    title = models.CharField("título", max_length=120)
    description = models.TextField("descripción", blank=True, default="")
    is_active = models.BooleanField("activa", default=True, db_index=True)
    deactivated_at = models.DateTimeField(
        "fecha de baja", null=True, blank=True
    )
    created_at = models.DateTimeField("fecha de creación", auto_now_add=True)

    class Meta:
        verbose_name = "vertical"
        verbose_name_plural = "verticales"
        ordering = ["title", "-id"]
        constraints = [
            models.UniqueConstraint(
                Lower("title"),
                "user",
                condition=Q(is_active=True),
                name="unique_active_vertical_title_per_user",
            )
        ]

    def clean(self):
        super().clean()
        self.title = " ".join((self.title or "").strip().split())
        self.description = (self.description or "").strip()
        if not self.title:
            raise ValidationError(
                {"title": "El título de la vertical es obligatorio."}
            )

        if self.is_active and self.user_id:
            target_key = normalize_vertical_title_key(self.title)
            active_qs = Vertical.objects.filter(
                user_id=self.user_id, is_active=True
            )
            if self.pk:
                active_qs = active_qs.exclude(pk=self.pk)
            for existing in active_qs:
                if (
                    existing.title.strip().lower() == self.title.lower()
                    or normalize_vertical_title_key(existing.title)
                    == target_key
                ):
                    raise ValidationError(
                        {
                            "title": "Ya existe una vertical activa con este título."
                        }
                    )

    def save(self, *args, **kwargs):
        self.title = " ".join((self.title or "").strip().split())
        self.description = (self.description or "").strip()
        super().save(*args, **kwargs)

    def deactivate(self):
        """Realiza la baja lógica de la vertical sin eliminarla físicamente."""
        self.is_active = False
        self.deactivated_at = timezone.now()
        self.save(update_fields=["is_active", "deactivated_at"])

    def __str__(self):
        if not self.is_active:
            return f"{self.title} (Inactiva)"
        return self.title


class Transaction(models.Model):
    """
    Registro contable de flujo de caja y devengado (Ingreso o Gasto) perteneciente a un usuario.
    Estructura contable operativa enriquecida con Medio de Pago, Estado de Pago y Fecha de Operación
    para generar automáticamente asientos de partida doble en segundo plano sin fricción en la UI.
    """

    class TransactionType(models.TextChoices):
        INCOME = "INGRESO", "Ingreso"
        EXPENSE = "GASTO", "Gasto"

    class Currency(models.TextChoices):
        ARS = "ARS", "ARS"
        USD = "USD", "USD"

    class PaymentMethod(models.TextChoices):
        BANK = "BANCO", "Banco / Transferencia"
        CASH = "EFECTIVO", "Caja Efectivo"
        WALLET = "BILLETERA", "Billetera Virtual"

    class PaymentStatus(models.TextChoices):
        PAID = "REALIZADO", "Cobrado / Pagado"
        PENDING = "PENDIENTE", "Pendiente (Cta. Cte.)"

    user = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.CASCADE,
        related_name="transactions",
        verbose_name="usuario",
    )
    date = models.DateField("fecha", db_index=True)
    vertical = models.ForeignKey(
        Vertical,
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        related_name="transactions",
        verbose_name="vertical",
    )
    transaction_type = models.CharField(
        "tipo",
        max_length=10,
        choices=TransactionType.choices,
        default=TransactionType.INCOME,
        db_index=True,
    )
    concept = models.CharField("concepto", max_length=150)
    client = models.ForeignKey(
        Cliente,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="transactions",
        verbose_name="cliente",
    )
    detail = models.CharField("detalle", max_length=255, blank=True, default="")
    amount = models.DecimalField(
        "monto",
        max_digits=14,
        decimal_places=2,
        validators=[MinValueValidator(Decimal("0.01"))],
    )
    currency = models.CharField(
        "moneda",
        max_length=3,
        choices=Currency.choices,
        default=Currency.ARS,
        db_index=True,
    )
    payment_method = models.CharField(
        "medio de pago",
        max_length=15,
        choices=PaymentMethod.choices,
        default=PaymentMethod.BANK,
        db_index=True,
    )
    payment_status = models.CharField(
        "estado de pago",
        max_length=15,
        choices=PaymentStatus.choices,
        default=PaymentStatus.PAID,
        db_index=True,
    )
    payment_date = models.DateField(
        "fecha de cobro o pago",
        null=True,
        blank=True,
        db_index=True,
    )
    created_at = models.DateTimeField("fecha de creación", auto_now_add=True)
    updated_at = models.DateTimeField("última actualización", auto_now=True)

    class Meta:
        verbose_name = "transacción"
        verbose_name_plural = "transacciones"
        ordering = ["-date", "-id"]
        indexes = [
            models.Index(fields=["user", "-date"], name="idx_tx_user_date"),
            models.Index(
                fields=["user", "transaction_type"], name="idx_tx_user_type"
            ),
            models.Index(
                fields=["user", "currency"], name="idx_tx_user_currency"
            ),
        ]

    def __init__(self, *args, **kwargs):
        raw_vertical = kwargs.get("vertical", None)
        if isinstance(raw_vertical, str):
            raw_str = raw_vertical.strip()
            if not raw_str:
                kwargs["vertical"] = None
            else:
                user_obj = kwargs.get("user")
                user_id = kwargs.get("user_id") or getattr(user_obj, "id", None)
                if user_id:
                    vert = Vertical.objects.filter(
                        user_id=user_id, title__iexact=raw_str
                    ).order_by("-is_active", "-id").first()
                    if vert is None:
                        vert = Vertical.objects.create(
                            user_id=user_id, title=raw_str, is_active=True
                        )
                    kwargs["vertical"] = vert
                else:
                    kwargs["vertical"] = None
        super().__init__(*args, **kwargs)

    @property
    def vertical_title(self):
        return self.vertical.title if self.vertical_id and self.vertical else ""

    def clean(self):
        super().clean()
        if not self.payment_method:
            self.payment_method = self.PaymentMethod.BANK
        if not self.payment_status:
            self.payment_status = self.PaymentStatus.PAID
        if (
            self.payment_status == self.PaymentStatus.PAID
            and self.payment_date is None
            and self.date is not None
        ):
            self.payment_date = self.date
        if self.vertical_id is None or self.vertical is None:
            raise ValidationError(
                {
                    "vertical": "Debe seleccionar una vertical de negocio activa para la transacci\u00f3n."
                }
            )
        if self.user_id and self.vertical.user_id != self.user_id:
            raise ValidationError(
                {
                    "vertical": "La vertical seleccionada no pertenece a su cuenta."
                }
            )
        if not self.vertical.is_active:
            allow_historical = False
            if self.pk:
                original_vertical_id = (
                    Transaction.objects.filter(pk=self.pk)
                    .values_list("vertical_id", flat=True)
                    .first()
                )
                if original_vertical_id == self.vertical_id:
                    allow_historical = True
            if not allow_historical:
                raise ValidationError(
                    {
                        "vertical": "No se puede asignar una vertical dada de baja (inactiva) a la transacci\u00f3n."
                    }
                )

        from .accounting import validate_and_normalize_concept

        try:
            self.concept = validate_and_normalize_concept(
                self.concept,
                transaction_type=self.transaction_type,
                user=self.user if self.user_id else None,
                raw_detail=self.detail,
                using=self._state.db or "default",
            )
        except ValueError as err:
            raise ValidationError({"concept": str(err)})

    def save(self, *args, **kwargs):
        skip_accounting_sync = kwargs.pop("skip_accounting_sync", False)
        if self.transaction_type == "EGRESO":
            self.transaction_type = self.TransactionType.EXPENSE
        if self.user_id is None and self.client_id is not None:
            self.user_id = self.client.user_id
        if not self.payment_method:
            self.payment_method = self.PaymentMethod.BANK
        if not self.payment_status:
            self.payment_status = self.PaymentStatus.PAID
        if (
            self.payment_status == self.PaymentStatus.PAID
            and self.payment_date is None
            and self.date is not None
        ):
            self.payment_date = self.date
        db_using = kwargs.get("using") or self._state.db or "default"
        with db_transaction.atomic(using=db_using):
            super().save(*args, **kwargs)
            if not skip_accounting_sync and self.pk and self.user_id:
                from .accounting import sync_transaction_journal_entry

                sync_transaction_journal_entry(
                    self, using=db_using
                )

    def __str__(self):
        return (
            f"{self.date} | {self.get_transaction_type_display()} | "
            f"{self.currency} {self.amount} — {self.concept}"
        )


class PeriodoContable(models.Model):
    """
    Período contable mensual por usuario (control de apertura, revisión y cierre).
    Impide confirmaciones o modificaciones retroactivas cuando el estado es CERRADO.
    """

    class Estado(models.TextChoices):
        ABIERTO = "ABIERTO", "Abierto"
        REVISADO = "REVISADO", "Revisado"
        CERRADO = "CERRADO", "Cerrado"

    user = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.CASCADE,
        related_name="periodos_contables",
        verbose_name="usuario",
    )
    anio = models.PositiveIntegerField(
        "año",
        validators=[MinValueValidator(2000)],
    )
    mes = models.PositiveSmallIntegerField("mes")
    fecha_inicio = models.DateField("fecha de inicio")
    fecha_fin = models.DateField("fecha de fin")
    estado = models.CharField(
        "estado",
        max_length=15,
        choices=Estado.choices,
        default=Estado.ABIERTO,
    )
    cerrado_en = models.DateTimeField("cerrado en", null=True, blank=True)

    class Meta:
        db_table = "periodos_contables"
        verbose_name = "período contable"
        verbose_name_plural = "períodos contables"
        ordering = ["-anio", "-mes"]
        constraints = [
            models.UniqueConstraint(
                fields=["user", "anio", "mes"],
                name="uq_periodo_user_anio_mes",
            ),
            models.CheckConstraint(
                check=Q(mes__gte=1, mes__lte=12),
                name="chk_periodo_mes_valido",
            ),
        ]

    def __str__(self):
        return f"{self.anio}-{self.mes:02d} ({self.estado})"


class PlanCuentas(models.Model):
    """
    Plan de Cuentas jerárquico alineado con RT 41 / RT 8 y RT 9 (FACPCE).
    Separa cuentas patrimoniales (Corriente / No Corriente / PN) y de resultados.
    """

    class TipoCuenta(models.TextChoices):
        ACTIVO = "ACTIVO", "Activo"
        PASIVO = "PASIVO", "Pasivo"
        PATRIMONIO_NETO = "PATRIMONIO_NETO", "Patrimonio Neto"
        INGRESO = "INGRESO", "Ingreso"
        EGRESO = "EGRESO", "Egreso"

    class NaturalezaSaldo(models.TextChoices):
        DEUDORA = "DEUDORA", "Deudora"
        ACREEDORA = "ACREEDORA", "Acreedora"

    class SeccionReporte(models.TextChoices):
        ACTIVO_CORRIENTE = "ACTIVO_CORRIENTE", "Activo Corriente"
        ACTIVO_NO_CORRIENTE = "ACTIVO_NO_CORRIENTE", "Activo No Corriente"
        PASIVO_CORRIENTE = "PASIVO_CORRIENTE", "Pasivo Corriente"
        PASIVO_NO_CORRIENTE = "PASIVO_NO_CORRIENTE", "Pasivo No Corriente"
        PATRIMONIO_NETO = "PATRIMONIO_NETO", "Patrimonio Neto"
        INGRESOS_OPERATIVOS = "INGRESOS_OPERATIVOS", "Ingresos Operativos"
        COSTO_VENTAS = "COSTO_VENTAS", "Costo de Ventas"
        GASTOS_OPERATIVOS = "GASTOS_OPERATIVOS", "Gastos Operativos"
        RESULTADOS_FINANCIEROS_Y_TENENCIA = (
            "RESULTADOS_FINANCIEROS_Y_TENENCIA",
            "Resultados Financieros y por Tenencia",
        )

    codigo = models.CharField("código", max_length=20, unique=True)
    nombre = models.CharField("nombre", max_length=150)
    tipo_cuenta = models.CharField(
        "tipo de cuenta",
        max_length=20,
        choices=TipoCuenta.choices,
    )
    naturaleza_saldo = models.CharField(
        "naturaleza de saldo",
        max_length=10,
        choices=NaturalezaSaldo.choices,
    )
    seccion_reporte = models.CharField(
        "sección de reporte",
        max_length=35,
        choices=SeccionReporte.choices,
        db_index=True,
    )
    rubro = models.CharField("rubro", max_length=80)
    cuenta_padre = models.ForeignKey(
        "self",
        on_delete=models.RESTRICT,
        null=True,
        blank=True,
        related_name="subcuentas",
        verbose_name="cuenta padre",
    )
    es_imputable = models.BooleanField("es imputable", default=True)
    es_monetaria = models.BooleanField("es monetaria", default=True)
    activa = models.BooleanField("activa", default=True)

    class Meta:
        db_table = "plan_cuentas"
        verbose_name = "cuenta contable"
        verbose_name_plural = "plan de cuentas"
        ordering = ["codigo"]
        constraints = [
            models.CheckConstraint(
                check=(
                    Q(
                        tipo_cuenta__in=["ACTIVO", "EGRESO"],
                        naturaleza_saldo="DEUDORA",
                    )
                    | Q(
                        tipo_cuenta__in=[
                            "PASIVO",
                            "PATRIMONIO_NETO",
                            "INGRESO",
                        ],
                        naturaleza_saldo="ACREEDORA",
                    )
                ),
                name="chk_plan_cuentas_naturaleza_tipo",
            )
        ]

    def __str__(self):
        return f"{self.codigo} - {self.nombre}"


class ReglaMapeoContable(models.Model):
    """
    Tabla puente de mapeo que traduce automáticamente una operación simple cargada
    por el dueño del negocio (Tipo + Concepto + Estado/Medio) a sus cuentas contables
    de partida doble sin exponer cuentas deudoras ni acreedoras en la UI.
    """

    user = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.CASCADE,
        null=True,
        blank=True,
        related_name="reglas_mapeo",
        verbose_name="usuario (nulo = regla global)",
    )
    transaction_type = models.CharField(
        "tipo de movimiento",
        max_length=10,
        choices=Transaction.TransactionType.choices,
        db_index=True,
    )
    concept_key = models.CharField(
        "clave de concepto normalizada",
        max_length=150,
        db_index=True,
    )
    display_concept = models.CharField("nombre sugerido en UI", max_length=150)
    cuenta_contable = models.ForeignKey(
        PlanCuentas,
        on_delete=models.RESTRICT,
        related_name="reglas_principales",
        verbose_name="cuenta contable principal",
    )
    cuenta_contrapartida_pendiente = models.ForeignKey(
        PlanCuentas,
        on_delete=models.RESTRICT,
        null=True,
        blank=True,
        related_name="reglas_contrapartida_pendiente",
        verbose_name="cuenta contrapartida cuando queda pendiente",
    )
    es_operativo_pnl = models.BooleanField(
        "es operativo en P&L",
        default=True,
    )
    activa = models.BooleanField("activa", default=True)

    class Meta:
        db_table = "reglas_mapeo_contable"
        verbose_name = "regla de mapeo contable"
        verbose_name_plural = "reglas de mapeo contable"
        ordering = ["transaction_type", "display_concept"]
        constraints = [
            models.UniqueConstraint(
                fields=["user", "transaction_type", "concept_key"],
                name="uq_regla_user_tipo_concepto",
            )
        ]

    def __str__(self):
        return (
            f"{self.transaction_type} | '{self.display_concept}' -> "
            f"{self.cuenta_contable.codigo} ({self.cuenta_contable.nombre})"
        )


class Asiento(models.Model):
    """
    Cabecera del Asiento Contable en el Libro Diario.
    Generado automáticamente desde la ingesta simple de Transaction o por ajustes contables.
    """

    class OrigenCarga(models.TextChoices):
        APERTURA = "APERTURA", "Apertura"
        INGESTA_SIMPLE = "INGESTA_SIMPLE", "Ingesta Simple"
        AJUSTE_CONTABLE = "AJUSTE_CONTABLE", "Ajuste Contable"
        CIERRE = "CIERRE", "Cierre"

    class Estado(models.TextChoices):
        BORRADOR = "BORRADOR", "Borrador"
        CONFIRMADO = "CONFIRMADO", "Confirmado"
        ANULADO = "ANULADO", "Anulado"

    user = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.CASCADE,
        related_name="asientos",
        verbose_name="usuario",
    )
    transaction = models.OneToOneField(
        Transaction,
        on_delete=models.CASCADE,
        null=True,
        blank=True,
        related_name="asiento",
        verbose_name="transacción origen",
    )
    vertical = models.ForeignKey(
        Vertical,
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        related_name="asientos",
        verbose_name="vertical",
    )
    cliente = models.ForeignKey(
        Cliente,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="asientos",
        verbose_name="cliente",
    )
    numero_asiento = models.PositiveBigIntegerField("número de asiento")
    periodo = models.ForeignKey(
        PeriodoContable,
        on_delete=models.RESTRICT,
        null=True,
        blank=True,
        related_name="asientos",
        verbose_name="período contable",
    )
    fecha_devengado = models.DateField("fecha de devengado", db_index=True)
    fecha_operacion = models.DateField("fecha de operación", db_index=True)
    origen_carga = models.CharField(
        "origen de carga",
        max_length=20,
        choices=OrigenCarga.choices,
        default=OrigenCarga.INGESTA_SIMPLE,
    )
    descripcion = models.TextField("descripción")
    estado = models.CharField(
        "estado",
        max_length=15,
        choices=Estado.choices,
        default=Estado.CONFIRMADO,
        db_index=True,
    )
    creado_en = models.DateTimeField("creado en", auto_now_add=True)

    class Meta:
        db_table = "asientos"
        verbose_name = "asiento contable"
        verbose_name_plural = "asientos contables"
        ordering = ["-fecha_devengado", "-numero_asiento"]
        constraints = [
            models.UniqueConstraint(
                fields=["user", "numero_asiento"],
                name="uq_asiento_user_numero",
            )
        ]

    def __str__(self):
        return f"Asiento #{self.numero_asiento} ({self.fecha_devengado}) — {self.descripcion}"


class AsientoDetalle(models.Model):
    """
    Renglón de Partida Doble de un Asiento Contable (Debe / Haber + Moneda y Tipo de Cambio).
    Garantiza que cada línea tenga exclusivamente Debe > 0 o Haber > 0.
    """

    asiento = models.ForeignKey(
        Asiento,
        on_delete=models.CASCADE,
        related_name="detalles",
        verbose_name="asiento",
    )
    renglon = models.PositiveSmallIntegerField("renglón")
    cuenta = models.ForeignKey(
        PlanCuentas,
        on_delete=models.RESTRICT,
        related_name="movimientos",
        verbose_name="cuenta contable",
    )
    debe = models.DecimalField(
        "debe",
        max_digits=18,
        decimal_places=2,
        default=Decimal("0.00"),
        validators=[MinValueValidator(Decimal("0.00"))],
    )
    haber = models.DecimalField(
        "haber",
        max_digits=18,
        decimal_places=2,
        default=Decimal("0.00"),
        validators=[MinValueValidator(Decimal("0.00"))],
    )
    moneda = models.CharField(
        "moneda",
        max_length=3,
        choices=Transaction.Currency.choices,
        default=Transaction.Currency.ARS,
    )
    tipo_cambio = models.DecimalField(
        "tipo de cambio",
        max_digits=18,
        decimal_places=6,
        default=Decimal("1.000000"),
        validators=[MinValueValidator(Decimal("0.000001"))],
    )
    importe_moneda_orig = models.DecimalField(
        "importe moneda original",
        max_digits=18,
        decimal_places=2,
        null=True,
        blank=True,
    )
    detalle_linea = models.CharField(
        "detalle de línea",
        max_length=200,
        blank=True,
        default="",
    )

    class Meta:
        db_table = "asientos_detalle"
        verbose_name = "detalle de asiento"
        verbose_name_plural = "detalles de asientos"
        ordering = ["asiento", "renglon"]
        constraints = [
            models.UniqueConstraint(
                fields=["asiento", "renglon"],
                name="uq_asiento_renglon",
            ),
            models.CheckConstraint(
                check=(Q(debe__gt=0, haber=0) | Q(haber__gt=0, debe=0)),
                name="chk_debe_o_haber",
            ),
        ]

    def __str__(self):
        side = f"D: {self.debe}" if self.debe > 0 else f"H: {self.haber}"
        return f"Renglón {self.renglon} | {self.cuenta.codigo} | {side}"
