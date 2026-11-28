"""
Configuración del panel de administración para la aplicación app.
Adapta UserAdmin al modelo CustomUser sin el campo username y expone el Libro Diario
y el Plan de Cuentas para auditoría contable.
"""

from django.contrib import admin
from django.contrib.auth.admin import UserAdmin

from .forms import CustomUserChangeForm, CustomUserCreationForm
from .models import (
    Asiento,
    AsientoDetalle,
    Cliente,
    CustomUser,
    PeriodoContable,
    PlanCuentas,
    ReglaMapeoContable,
    Transaction,
    Vertical,
)


@admin.register(CustomUser)
class CustomUserAdmin(UserAdmin):
    """Administración de CustomUser basada exclusivamente en correo electrónico."""

    add_form = CustomUserCreationForm
    form = CustomUserChangeForm
    model = CustomUser

    list_display = ("email", "is_staff", "is_active", "date_joined")
    list_filter = ("is_staff", "is_superuser", "is_active", "groups")
    search_fields = ("email", "first_name", "last_name")
    ordering = ("email",)

    fieldsets = (
        (None, {"fields": ("email", "password")}),
        ("Información personal", {"fields": ("first_name", "last_name")}),
        (
            "Permisos",
            {
                "fields": (
                    "is_active",
                    "is_staff",
                    "is_superuser",
                    "groups",
                    "user_permissions",
                )
            },
        ),
        ("Fechas importantes", {"fields": ("last_login", "date_joined")}),
    )

    add_fieldsets = (
        (
            None,
            {
                "classes": ("wide",),
                "fields": (
                    "email",
                    "password1",
                    "password2",
                    "is_staff",
                    "is_active",
                ),
            },
        ),
    )


@admin.register(Cliente)
class ClienteAdmin(admin.ModelAdmin):
    list_display = (
        "nombre_completo",
        "user",
        "email",
        "telefono",
        "sexo",
        "documentacion",
        "created_at",
    )
    search_fields = ("nombre_completo", "email", "user__email")
    list_filter = ("sexo", "created_at")


@admin.register(Vertical)
class VerticalAdmin(admin.ModelAdmin):
    list_display = (
        "id",
        "title",
        "user",
        "is_active",
        "deactivated_at",
        "created_at",
    )
    list_filter = ("is_active", "created_at")
    search_fields = ("title", "description", "user__email")
    ordering = ("-is_active", "title")


@admin.register(Transaction)
class TransactionAdmin(admin.ModelAdmin):
    list_display = (
        "date",
        "vertical",
        "transaction_type",
        "concept",
        "client",
        "detail",
        "amount",
        "currency",
        "payment_method",
        "payment_status",
        "user",
    )
    list_filter = (
        "transaction_type",
        "currency",
        "payment_method",
        "payment_status",
        "vertical",
        "date",
    )
    search_fields = (
        "concept",
        "detail",
        "vertical__title",
        "client__nombre_completo",
        "user__email",
    )
    ordering = ("-date", "-id")


@admin.register(PlanCuentas)
class PlanCuentasAdmin(admin.ModelAdmin):
    list_display = (
        "codigo",
        "nombre",
        "tipo_cuenta",
        "naturaleza_saldo",
        "seccion_reporte",
        "rubro",
        "es_imputable",
        "activa",
    )
    list_filter = ("tipo_cuenta", "seccion_reporte", "es_imputable", "activa")
    search_fields = ("codigo", "nombre", "rubro")
    ordering = ("codigo",)


@admin.register(PeriodoContable)
class PeriodoContableAdmin(admin.ModelAdmin):
    list_display = (
        "user",
        "anio",
        "mes",
        "fecha_inicio",
        "fecha_fin",
        "estado",
        "cerrado_en",
    )
    list_filter = ("estado", "anio", "mes")
    search_fields = ("user__email",)


@admin.register(ReglaMapeoContable)
class ReglaMapeoContableAdmin(admin.ModelAdmin):
    list_display = (
        "transaction_type",
        "display_concept",
        "concept_key",
        "cuenta_contable",
        "cuenta_contrapartida_pendiente",
        "es_operativo_pnl",
        "user",
        "activa",
    )
    list_filter = ("transaction_type", "es_operativo_pnl", "activa")
    search_fields = ("display_concept", "concept_key", "cuenta_contable__nombre")


class AsientoDetalleInline(admin.TabularInline):
    model = AsientoDetalle
    extra = 0


@admin.register(Asiento)
class AsientoAdmin(admin.ModelAdmin):
    list_display = (
        "numero_asiento",
        "user",
        "fecha_devengado",
        "fecha_operacion",
        "vertical",
        "descripcion",
        "origen_carga",
        "estado",
    )
    list_filter = ("estado", "origen_carga", "fecha_devengado")
    search_fields = ("descripcion", "user__email")
    inlines = [AsientoDetalleInline]
