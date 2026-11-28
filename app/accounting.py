"""
Motor de contabilidad de partida doble y servicio de sincronización automática de asientos.
Traduce transacciones operativas simples (Ingreso / Gasto) a asientos contables balanceados
(Debe = Haber) alineados con RT 41 / RT 8 y RT 9 (FACPCE) sin exponer complejidad en la UI.
"""

import calendar
from datetime import date
from decimal import Decimal, ROUND_HALF_UP
import unicodedata

from django.core.exceptions import ValidationError
from django.db import transaction as db_transaction
from django.db.models import Max, Sum


def normalize_accounting_key(raw_value):
    """
    Normaliza cadenas para comparación semántica determinística:
    convierte a minúsculas, elimina tildes/diacríticos y colapsa espacios.
    """
    text = str(raw_value or "").strip().lower()
    text = "".join(
        ch
        for ch in unicodedata.normalize("NFKD", text)
        if not unicodedata.combining(ch)
    )
    return " ".join(text.split())


# ==============================================================================
# 1. Plan de Cuentas Base para PyME Argentina (RT 41 / RT 8 & 9)
# ==============================================================================
BASE_CHART_OF_ACCOUNTS = [
    # ACTIVO CORRIENTE
    {
        "codigo": "1.1.01.01",
        "nombre": "Caja Efectivo",
        "tipo_cuenta": "ACTIVO",
        "naturaleza_saldo": "DEUDORA",
        "seccion_reporte": "ACTIVO_CORRIENTE",
        "rubro": "Caja y Bancos",
        "es_imputable": True,
        "es_monetaria": True,
    },
    {
        "codigo": "1.1.01.02",
        "nombre": "Bancos Cuenta Corriente / Caja de Ahorro",
        "tipo_cuenta": "ACTIVO",
        "naturaleza_saldo": "DEUDORA",
        "seccion_reporte": "ACTIVO_CORRIENTE",
        "rubro": "Caja y Bancos",
        "es_imputable": True,
        "es_monetaria": True,
    },
    {
        "codigo": "1.1.01.03",
        "nombre": "Billeteras Virtuales / Cobradoras",
        "tipo_cuenta": "ACTIVO",
        "naturaleza_saldo": "DEUDORA",
        "seccion_reporte": "ACTIVO_CORRIENTE",
        "rubro": "Caja y Bancos",
        "es_imputable": True,
        "es_monetaria": True,
    },
    {
        "codigo": "1.1.02.01",
        "nombre": "Colocaciones / Inversiones de Corto Plazo",
        "tipo_cuenta": "ACTIVO",
        "naturaleza_saldo": "DEUDORA",
        "seccion_reporte": "ACTIVO_CORRIENTE",
        "rubro": "Inversiones",
        "es_imputable": True,
        "es_monetaria": True,
    },
    {
        "codigo": "1.1.03.01",
        "nombre": "Deudores por Ventas",
        "tipo_cuenta": "ACTIVO",
        "naturaleza_saldo": "DEUDORA",
        "seccion_reporte": "ACTIVO_CORRIENTE",
        "rubro": "Créditos por Ventas",
        "es_imputable": True,
        "es_monetaria": True,
    },
    {
        "codigo": "1.1.03.02",
        "nombre": "Cheques / Valores a Cobrar",
        "tipo_cuenta": "ACTIVO",
        "naturaleza_saldo": "DEUDORA",
        "seccion_reporte": "ACTIVO_CORRIENTE",
        "rubro": "Créditos por Ventas",
        "es_imputable": True,
        "es_monetaria": True,
    },
    {
        "codigo": "1.1.04.01",
        "nombre": "IVA Crédito Fiscal",
        "tipo_cuenta": "ACTIVO",
        "naturaleza_saldo": "DEUDORA",
        "seccion_reporte": "ACTIVO_CORRIENTE",
        "rubro": "Otros Créditos",
        "es_imputable": True,
        "es_monetaria": True,
    },
    {
        "codigo": "1.1.04.02",
        "nombre": "Anticipos a Proveedores",
        "tipo_cuenta": "ACTIVO",
        "naturaleza_saldo": "DEUDORA",
        "seccion_reporte": "ACTIVO_CORRIENTE",
        "rubro": "Otros Créditos",
        "es_imputable": True,
        "es_monetaria": True,
    },
    {
        "codigo": "1.1.04.03",
        "nombre": "Saldos a Favor Impositivos (IIBB / Ganancias)",
        "tipo_cuenta": "ACTIVO",
        "naturaleza_saldo": "DEUDORA",
        "seccion_reporte": "ACTIVO_CORRIENTE",
        "rubro": "Otros Créditos",
        "es_imputable": True,
        "es_monetaria": True,
    },
    {
        "codigo": "1.1.05.01",
        "nombre": "Mercaderías / Insumos",
        "tipo_cuenta": "ACTIVO",
        "naturaleza_saldo": "DEUDORA",
        "seccion_reporte": "ACTIVO_CORRIENTE",
        "rubro": "Bienes de Cambio",
        "es_imputable": True,
        "es_monetaria": False,
    },
    # ACTIVO NO CORRIENTE
    {
        "codigo": "1.2.01.01",
        "nombre": "Rodados",
        "tipo_cuenta": "ACTIVO",
        "naturaleza_saldo": "DEUDORA",
        "seccion_reporte": "ACTIVO_NO_CORRIENTE",
        "rubro": "Bienes de Uso",
        "es_imputable": True,
        "es_monetaria": False,
    },
    {
        "codigo": "1.2.01.02",
        "nombre": "Instalaciones, Máquinas y Equipos",
        "tipo_cuenta": "ACTIVO",
        "naturaleza_saldo": "DEUDORA",
        "seccion_reporte": "ACTIVO_NO_CORRIENTE",
        "rubro": "Bienes de Uso",
        "es_imputable": True,
        "es_monetaria": False,
    },
    {
        "codigo": "1.2.01.03",
        "nombre": "Equipos de Cómputo y Muebles",
        "tipo_cuenta": "ACTIVO",
        "naturaleza_saldo": "DEUDORA",
        "seccion_reporte": "ACTIVO_NO_CORRIENTE",
        "rubro": "Bienes de Uso",
        "es_imputable": True,
        "es_monetaria": False,
    },
    {
        "codigo": "1.2.01.99",
        "nombre": "Depreciación Acumulada Bienes de Uso",
        "tipo_cuenta": "ACTIVO",
        "naturaleza_saldo": "DEUDORA",
        "seccion_reporte": "ACTIVO_NO_CORRIENTE",
        "rubro": "Bienes de Uso",
        "es_imputable": True,
        "es_monetaria": False,
    },
    # PASIVO CORRIENTE
    {
        "codigo": "2.1.01.01",
        "nombre": "Proveedores",
        "tipo_cuenta": "PASIVO",
        "naturaleza_saldo": "ACREEDORA",
        "seccion_reporte": "PASIVO_CORRIENTE",
        "rubro": "Deudas Comerciales",
        "es_imputable": True,
        "es_monetaria": True,
    },
    {
        "codigo": "2.1.02.01",
        "nombre": "IVA Débito Fiscal",
        "tipo_cuenta": "PASIVO",
        "naturaleza_saldo": "ACREEDORA",
        "seccion_reporte": "PASIVO_CORRIENTE",
        "rubro": "Deudas Fiscales",
        "es_imputable": True,
        "es_monetaria": True,
    },
    {
        "codigo": "2.1.02.02",
        "nombre": "Ingresos Brutos / Impuestos a Pagar",
        "tipo_cuenta": "PASIVO",
        "naturaleza_saldo": "ACREEDORA",
        "seccion_reporte": "PASIVO_CORRIENTE",
        "rubro": "Deudas Fiscales",
        "es_imputable": True,
        "es_monetaria": True,
    },
    {
        "codigo": "2.1.03.01",
        "nombre": "Remuneraciones y Cargas Sociales a Pagar",
        "tipo_cuenta": "PASIVO",
        "naturaleza_saldo": "ACREEDORA",
        "seccion_reporte": "PASIVO_CORRIENTE",
        "rubro": "Deudas Laborales y Previsionales",
        "es_imputable": True,
        "es_monetaria": True,
    },
    {
        "codigo": "2.1.04.01",
        "nombre": "Préstamos y Financiación a Corto Plazo",
        "tipo_cuenta": "PASIVO",
        "naturaleza_saldo": "ACREEDORA",
        "seccion_reporte": "PASIVO_CORRIENTE",
        "rubro": "Deudas Financieras",
        "es_imputable": True,
        "es_monetaria": True,
    },
    {
        "codigo": "2.1.05.01",
        "nombre": "Anticipos de Clientes",
        "tipo_cuenta": "PASIVO",
        "naturaleza_saldo": "ACREEDORA",
        "seccion_reporte": "PASIVO_CORRIENTE",
        "rubro": "Otras Deudas",
        "es_imputable": True,
        "es_monetaria": True,
    },
    # PASIVO NO CORRIENTE
    {
        "codigo": "2.2.01.01",
        "nombre": "Préstamos y Financiación a Largo Plazo",
        "tipo_cuenta": "PASIVO",
        "naturaleza_saldo": "ACREEDORA",
        "seccion_reporte": "PASIVO_NO_CORRIENTE",
        "rubro": "Deudas Financieras",
        "es_imputable": True,
        "es_monetaria": True,
    },
    # PATRIMONIO NETO
    {
        "codigo": "3.1.01.01",
        "nombre": "Capital Suscripto / Aportes",
        "tipo_cuenta": "PATRIMONIO_NETO",
        "naturaleza_saldo": "ACREEDORA",
        "seccion_reporte": "PATRIMONIO_NETO",
        "rubro": "Capital",
        "es_imputable": True,
        "es_monetaria": False,
    },
    {
        "codigo": "3.1.02.01",
        "nombre": "Ajuste de Capital / Reservas",
        "tipo_cuenta": "PATRIMONIO_NETO",
        "naturaleza_saldo": "ACREEDORA",
        "seccion_reporte": "PATRIMONIO_NETO",
        "rubro": "Reservas y Ajustes",
        "es_imputable": True,
        "es_monetaria": False,
    },
    {
        "codigo": "3.1.03.01",
        "nombre": "Resultados No Asignados / Acumulados",
        "tipo_cuenta": "PATRIMONIO_NETO",
        "naturaleza_saldo": "ACREEDORA",
        "seccion_reporte": "PATRIMONIO_NETO",
        "rubro": "Resultados Acumulados",
        "es_imputable": True,
        "es_monetaria": False,
    },
    # CUENTAS DE RESULTADO — INGRESOS
    {
        "codigo": "4.1.01.01",
        "nombre": "Ventas de Bienes",
        "tipo_cuenta": "INGRESO",
        "naturaleza_saldo": "ACREEDORA",
        "seccion_reporte": "INGRESOS_OPERATIVOS",
        "rubro": "Ingresos por Ventas",
        "es_imputable": True,
        "es_monetaria": True,
    },
    {
        "codigo": "4.1.01.02",
        "nombre": "Ingresos por Servicios / Honorarios",
        "tipo_cuenta": "INGRESO",
        "naturaleza_saldo": "ACREEDORA",
        "seccion_reporte": "INGRESOS_OPERATIVOS",
        "rubro": "Ingresos por Servicios",
        "es_imputable": True,
        "es_monetaria": True,
    },
    # CUENTAS DE RESULTADO — EGRESOS
    {
        "codigo": "5.1.01.01",
        "nombre": "Costo de Mercaderías / Servicios Vendidos",
        "tipo_cuenta": "EGRESO",
        "naturaleza_saldo": "DEUDORA",
        "seccion_reporte": "COSTO_VENTAS",
        "rubro": "Costo de Ventas",
        "es_imputable": True,
        "es_monetaria": True,
    },
    {
        "codigo": "5.2.01.01",
        "nombre": "Sueldos y Cargas Sociales",
        "tipo_cuenta": "EGRESO",
        "naturaleza_saldo": "DEUDORA",
        "seccion_reporte": "GASTOS_OPERATIVOS",
        "rubro": "Gastos de Administración y Comercialización",
        "es_imputable": True,
        "es_monetaria": True,
    },
    {
        "codigo": "5.2.01.02",
        "nombre": "Alquileres y Expensas",
        "tipo_cuenta": "EGRESO",
        "naturaleza_saldo": "DEUDORA",
        "seccion_reporte": "GASTOS_OPERATIVOS",
        "rubro": "Gastos de Administración y Comercialización",
        "es_imputable": True,
        "es_monetaria": True,
    },
    {
        "codigo": "5.2.01.03",
        "nombre": "Servicios, Comunicaciones y Software",
        "tipo_cuenta": "EGRESO",
        "naturaleza_saldo": "DEUDORA",
        "seccion_reporte": "GASTOS_OPERATIVOS",
        "rubro": "Gastos de Administración y Comercialización",
        "es_imputable": True,
        "es_monetaria": True,
    },
    {
        "codigo": "5.2.01.04",
        "nombre": "Marketing, Publicidad y Comisiones Comerciales",
        "tipo_cuenta": "EGRESO",
        "naturaleza_saldo": "DEUDORA",
        "seccion_reporte": "GASTOS_OPERATIVOS",
        "rubro": "Gastos de Administración y Comercialización",
        "es_imputable": True,
        "es_monetaria": True,
    },
    {
        "codigo": "5.2.01.05",
        "nombre": "Impuesto sobre los Ingresos Brutos (IIBB)",
        "tipo_cuenta": "EGRESO",
        "naturaleza_saldo": "DEUDORA",
        "seccion_reporte": "GASTOS_OPERATIVOS",
        "rubro": "Gastos de Administración y Comercialización",
        "es_imputable": True,
        "es_monetaria": True,
    },
    {
        "codigo": "5.2.01.06",
        "nombre": "Depreciaciones de Bienes de Uso",
        "tipo_cuenta": "EGRESO",
        "naturaleza_saldo": "DEUDORA",
        "seccion_reporte": "GASTOS_OPERATIVOS",
        "rubro": "Gastos de Administración y Comercialización",
        "es_imputable": True,
        "es_monetaria": False,
    },
    {
        "codigo": "5.3.01.01",
        "nombre": "Intereses, Comisiones Bancarias y Diferencias de Cambio",
        "tipo_cuenta": "EGRESO",
        "naturaleza_saldo": "DEUDORA",
        "seccion_reporte": "RESULTADOS_FINANCIEROS_Y_TENENCIA",
        "rubro": "Resultados Financieros y por Tenencia",
        "es_imputable": True,
        "es_monetaria": True,
    },
]

# ==============================================================================
# 2. Reglas Base de Mapeo (Concepto Simple de Usuario -> Cuenta Contable)
# ==============================================================================
BASE_MAPPING_RULES = [
    # --- INGRESOS ---
    {
        "transaction_type": "INGRESO",
        "concept_key": "cuota alumnos",
        "display_concept": "Cuota Alumnos",
        "cuenta_codigo": "4.1.01.02",
        "contrapartida_pendiente_codigo": "1.1.03.01",
        "es_operativo_pnl": True,
    },
    {
        "transaction_type": "INGRESO",
        "concept_key": "honorarios mensuales",
        "display_concept": "Honorarios Mensuales",
        "cuenta_codigo": "4.1.01.02",
        "contrapartida_pendiente_codigo": "1.1.03.01",
        "es_operativo_pnl": True,
    },
    {
        "transaction_type": "INGRESO",
        "concept_key": "planificaciones",
        "display_concept": "Planificaciones",
        "cuenta_codigo": "4.1.01.02",
        "contrapartida_pendiente_codigo": "1.1.03.01",
        "es_operativo_pnl": True,
    },
    {
        "transaction_type": "INGRESO",
        "concept_key": "venta de bienes",
        "display_concept": "Venta de Bienes",
        "cuenta_codigo": "4.1.01.01",
        "contrapartida_pendiente_codigo": "1.1.03.01",
        "es_operativo_pnl": True,
    },
    {
        "transaction_type": "INGRESO",
        "concept_key": "otros ingresos",
        "display_concept": "Otros Ingresos",
        "cuenta_codigo": "4.1.01.02",
        "contrapartida_pendiente_codigo": "1.1.03.01",
        "es_operativo_pnl": True,
    },
    {
        "transaction_type": "INGRESO",
        "concept_key": "*",
        "display_concept": "Ingresos por Servicios (General)",
        "cuenta_codigo": "4.1.01.02",
        "contrapartida_pendiente_codigo": "1.1.03.01",
        "es_operativo_pnl": True,
    },
    # --- GASTOS OPERATIVOS (OPEX) ---
    {
        "transaction_type": "GASTO",
        "concept_key": "sueldo",
        "display_concept": "Sueldo",
        "cuenta_codigo": "5.2.01.01",
        "contrapartida_pendiente_codigo": "2.1.03.01",
        "es_operativo_pnl": True,
    },
    {
        "transaction_type": "GASTO",
        "concept_key": "seguro medico",
        "display_concept": "Seguro medico",
        "cuenta_codigo": "5.2.01.01",
        "contrapartida_pendiente_codigo": "2.1.03.01",
        "es_operativo_pnl": True,
    },
    {
        "transaction_type": "GASTO",
        "concept_key": "alquiler",
        "display_concept": "Alquiler",
        "cuenta_codigo": "5.2.01.02",
        "contrapartida_pendiente_codigo": "2.1.01.01",
        "es_operativo_pnl": True,
    },
    {
        "transaction_type": "GASTO",
        "concept_key": "mantenimiento",
        "display_concept": "Mantenimiento",
        "cuenta_codigo": "5.2.01.02",
        "contrapartida_pendiente_codigo": "2.1.01.01",
        "es_operativo_pnl": True,
    },
    {
        "transaction_type": "GASTO",
        "concept_key": "luz",
        "display_concept": "Luz",
        "cuenta_codigo": "5.2.01.03",
        "contrapartida_pendiente_codigo": "2.1.01.01",
        "es_operativo_pnl": True,
    },
    {
        "transaction_type": "GASTO",
        "concept_key": "agua",
        "display_concept": "Agua",
        "cuenta_codigo": "5.2.01.03",
        "contrapartida_pendiente_codigo": "2.1.01.01",
        "es_operativo_pnl": True,
    },
    {
        "transaction_type": "GASTO",
        "concept_key": "internet",
        "display_concept": "Internet",
        "cuenta_codigo": "5.2.01.03",
        "contrapartida_pendiente_codigo": "2.1.01.01",
        "es_operativo_pnl": True,
    },
    {
        "transaction_type": "GASTO",
        "concept_key": "contador/monotributo",
        "display_concept": "Contador/monotributo",
        "cuenta_codigo": "5.2.01.03",
        "contrapartida_pendiente_codigo": "2.1.01.01",
        "es_operativo_pnl": True,
    },
    {
        "transaction_type": "GASTO",
        "concept_key": "licencias software",
        "display_concept": "Licencias Software",
        "cuenta_codigo": "5.2.01.03",
        "contrapartida_pendiente_codigo": "2.1.01.01",
        "es_operativo_pnl": True,
    },
    {
        "transaction_type": "GASTO",
        "concept_key": "impuestos y tasas",
        "display_concept": "Impuestos y Tasas",
        "cuenta_codigo": "5.2.01.05",
        "contrapartida_pendiente_codigo": "2.1.02.02",
        "es_operativo_pnl": True,
    },
    {
        "transaction_type": "GASTO",
        "concept_key": "marketing y eventos",
        "display_concept": "Marketing y Eventos",
        "cuenta_codigo": "5.2.01.04",
        "contrapartida_pendiente_codigo": "2.1.01.01",
        "es_operativo_pnl": True,
    },
    {
        "transaction_type": "GASTO",
        "concept_key": "insumos",
        "display_concept": "Insumos / Mercadería",
        "cuenta_codigo": "5.1.01.01",
        "contrapartida_pendiente_codigo": "2.1.01.01",
        "es_operativo_pnl": True,
    },
    {
        "transaction_type": "GASTO",
        "concept_key": "intereses y comisiones",
        "display_concept": "Intereses y Comisiones",
        "cuenta_codigo": "5.3.01.01",
        "contrapartida_pendiente_codigo": "2.1.04.01",
        "es_operativo_pnl": True,
    },
    {
        "transaction_type": "GASTO",
        "concept_key": "otros gastos",
        "display_concept": "Otros gastos",
        "cuenta_codigo": "5.2.01.03",
        "contrapartida_pendiente_codigo": "2.1.01.01",
        "es_operativo_pnl": True,
    },
    # --- NO OPERATIVOS / PATRIMONIALES (CAPEX Y DEUDA) ---
    {
        "transaction_type": "GASTO",
        "concept_key": "equipamiento",
        "display_concept": "Equipamiento",
        "cuenta_codigo": "1.2.01.02",
        "contrapartida_pendiente_codigo": "2.1.01.01",
        "es_operativo_pnl": False,
    },
    {
        "transaction_type": "GASTO",
        "concept_key": "estructura",
        "display_concept": "Estructura",
        "cuenta_codigo": "1.2.01.02",
        "contrapartida_pendiente_codigo": "2.1.01.01",
        "es_operativo_pnl": False,
    },
    {
        "transaction_type": "GASTO",
        "concept_key": "deuda",
        "display_concept": "Deuda",
        "cuenta_codigo": "2.1.04.01",
        "contrapartida_pendiente_codigo": "2.1.04.01",
        "es_operativo_pnl": False,
    },
    {
        "transaction_type": "GASTO",
        "concept_key": "*",
        "display_concept": "Gastos Operativos (General)",
        "cuenta_codigo": "5.2.01.03",
        "contrapartida_pendiente_codigo": "2.1.01.01",
        "es_operativo_pnl": True,
    },
]

# Código de cuenta de tesorería según medio de pago
TREASURY_ACCOUNT_BY_METHOD = {
    "EFECTIVO": "1.1.01.01",
    "BANCO": "1.1.01.02",
    "BILLETERA": "1.1.01.03",
}


def infer_normalized_concept_from_detail(raw_concept, raw_detail, transaction_type):
    """
    Normaliza conceptos históricos ambiguos (como 'Otros gastos') inspeccionando el detalle
    sin depender de IDs primarios fijos, garantizando comportamiento idéntico en local y EC2.
    Retorna el nombre de concepto limpio (o el original si ya es específico).
    """
    concept_clean = " ".join(str(raw_concept or "").strip().split())
    norm_concept = normalize_accounting_key(concept_clean)
    norm_detail = normalize_accounting_key(raw_detail)

    if transaction_type == "GASTO" and norm_concept == "otros gastos":
        if any(
            kw in norm_detail
            for kw in ("disco", "maquina", "equipo", "mancuerna", "barra", "rack")
        ):
            return "Equipamiento"
        if any(
            kw in norm_detail
            for kw in ("pegamento", "piso", "pintura", "arreglo", "reparacion", "mantenimiento")
        ):
            return "Mantenimiento"
        if any(
            kw in norm_detail
            for kw in ("municipalidad", "impuesto", "tasa", "monotributo", "afip", "arba", "iibb")
        ):
            return "Impuestos y Tasas"
        if any(
            kw in norm_detail
            for kw in ("primavera", "evento", "publicidad", "marketing", "anuncio", "campana")
        ):
            return "Marketing y Eventos"

    return concept_clean


def _query_active_db_concept_rules(user=None, using="default"):
    """
    Consulta directamente en PostgreSQL (tabla reglas_mapeo_contable) las reglas de
    conceptos activas (globales y espec?ficas del usuario), sembrando la tabla base
    ?nicamente si a?n no existen registros en ReglaMapeoContable.
    """
    from .models import ReglaMapeoContable
    from django.db.models import Q

    if not ReglaMapeoContable.objects.using(using).exists():
        ensure_base_chart_and_rules(using=using)

    user_filter = Q(user__isnull=True)
    if user is not None and getattr(user, "id", None):
        user_filter |= Q(user_id=user.id)

    return list(
        ReglaMapeoContable.objects.using(using)
        .filter(user_filter, activa=True)
        .exclude(concept_key="*")
        .order_by("id")
        .values_list("concept_key", "display_concept")
    )


def get_available_concepts_list(user=None, using="default"):
    """
    Retorna la lista ordenada de conceptos disponibles (display_concept) le?da
    directamente desde la tabla `reglas_mapeo_contable` de PostgreSQL.
    """
    seen = set()
    concepts = []
    for _, disp in _query_active_db_concept_rules(user=user, using=using):
        norm = normalize_accounting_key(disp)
        if norm and norm not in seen:
            seen.add(norm)
            concepts.append(disp)
    return concepts


def get_available_concepts_catalog(user=None, using="default"):
    """
    Retorna un diccionario {clave_normalizada: display_concept} construido directamente
    desde los registros activos de `ReglaMapeoContable` en la base de datos.
    """
    catalog = {}
    for c_key, disp in _query_active_db_concept_rules(user=user, using=using):
        catalog[normalize_accounting_key(c_key)] = disp
        catalog[normalize_accounting_key(disp)] = disp
    return catalog


def validate_and_normalize_concept(
    raw_concept,
    transaction_type=None,
    user=None,
    raw_detail="",
    using="default",
):
    """
    Valida que el concepto ingresado exista dentro de las opciones disponibles del cat?logo
    contable. Si existe (comparaci?n insensible a may?sculas y tildes), retorna su nombre
    can?nico; de lo contrario, lanza ValueError.
    """
    concept_clean = " ".join(str(raw_concept or "").strip().split())
    if not concept_clean:
        raise ValueError("El concepto es obligatorio.")

    tx_type = (
        "GASTO"
        if str(transaction_type or "").strip().upper() in ("GASTO", "EGRESO")
        else "INGRESO"
    )
    effective_concept = infer_normalized_concept_from_detail(
        concept_clean, raw_detail, tx_type
    )
    norm_key = normalize_accounting_key(effective_concept)
    catalog = get_available_concepts_catalog(user=user, using=using)

    if norm_key not in catalog:
        raise ValueError(
            f"El concepto '{concept_clean}' no es v?lido. Debe elegir una de las opciones disponibles."
        )

    return catalog[norm_key]


def ensure_base_chart_and_rules(using="default", apps_registry=None):
    """
    Asegura de forma idempotente que existan las 34 cuentas del Plan de Cuentas base
    y las reglas de mapeo contable en la base de datos indicada.
    """
    if apps_registry is not None:
        PlanCuentas = apps_registry.get_model("app", "PlanCuentas")
        ReglaMapeoContable = apps_registry.get_model("app", "ReglaMapeoContable")
    else:
        from .models import PlanCuentas, ReglaMapeoContable

    accounts_by_code = {}
    for item in BASE_CHART_OF_ACCOUNTS:
        acc, _ = PlanCuentas.objects.using(using).update_or_create(
            codigo=item["codigo"],
            defaults={
                "nombre": item["nombre"],
                "tipo_cuenta": item["tipo_cuenta"],
                "naturaleza_saldo": item["naturaleza_saldo"],
                "seccion_reporte": item["seccion_reporte"],
                "rubro": item["rubro"],
                "es_imputable": item["es_imputable"],
                "es_monetaria": item["es_monetaria"],
                "activa": True,
            },
        )
        accounts_by_code[acc.codigo] = acc

    for rule_def in BASE_MAPPING_RULES:
        cuenta_principal = accounts_by_code[rule_def["cuenta_codigo"]]
        cuenta_pend = accounts_by_code.get(
            rule_def["contrapartida_pendiente_codigo"]
        )
        ReglaMapeoContable.objects.using(using).update_or_create(
            user=None,
            transaction_type=rule_def["transaction_type"],
            concept_key=rule_def["concept_key"],
            defaults={
                "display_concept": rule_def["display_concept"],
                "cuenta_contable": cuenta_principal,
                "cuenta_contrapartida_pendiente": cuenta_pend,
                "es_operativo_pnl": rule_def["es_operativo_pnl"],
                "activa": True,
            },
        )

    return accounts_by_code


def get_or_create_accounting_period(user_id, target_date, using="default", apps_registry=None):
    """
    Obtiene o crea el PeriodoContable (año, mes) para el usuario y fecha de devengado dada.
    """
    if apps_registry is not None:
        PeriodoContable = apps_registry.get_model("app", "PeriodoContable")
    else:
        from .models import PeriodoContable

    year = target_date.year
    month = target_date.month
    last_day = calendar.monthrange(year, month)[1]
    start_d = date(year, month, 1)
    end_d = date(year, month, last_day)

    periodo, _ = PeriodoContable.objects.using(using).get_or_create(
        user_id=user_id,
        anio=year,
        mes=month,
        defaults={
            "fecha_inicio": start_d,
            "fecha_fin": end_d,
            "estado": "ABIERTO",
        },
    )
    return periodo


def resolve_double_entry_accounts(
    tx,
    using="default",
    apps_registry=None,
    accounts_cache=None,
    rules_cache=None,
):
    """
    Resuelve de manera determinística el par (cuenta_debe, cuenta_haber) para una Transaction
    a partir de su tipo, concepto (y detalle en caso de 'Otros gastos'), medio y estado de pago.
    """
    if apps_registry is not None:
        PlanCuentas = apps_registry.get_model("app", "PlanCuentas")
        ReglaMapeoContable = apps_registry.get_model("app", "ReglaMapeoContable")
    else:
        from .models import PlanCuentas, ReglaMapeoContable

    if accounts_cache is None:
        accounts_cache = {
            a.codigo: a for a in PlanCuentas.objects.using(using).all()
        }
        if not accounts_cache:
            accounts_cache = ensure_base_chart_and_rules(
                using=using, apps_registry=apps_registry
            )

    tx_type = "GASTO" if tx.transaction_type in ("GASTO", "EGRESO") else "INGRESO"
    effective_concept = infer_normalized_concept_from_detail(
        tx.concept, tx.detail, tx_type
    )
    norm_key = normalize_accounting_key(effective_concept)

    # Buscar regla específica del usuario o regla global del sistema
    rule = None
    if rules_cache is not None:
        rule = (
            rules_cache.get((tx.user_id, tx_type, norm_key))
            or rules_cache.get((None, tx_type, norm_key))
            or rules_cache.get((tx.user_id, tx_type, "*"))
            or rules_cache.get((None, tx_type, "*"))
        )
    else:
        qs = ReglaMapeoContable.objects.using(using).select_related(
            "cuenta_contable", "cuenta_contrapartida_pendiente"
        ).filter(
            transaction_type=tx_type,
            concept_key__in=[norm_key, "*"],
            activa=True,
        )
        candidates = list(qs)
        for cand in candidates:
            if cand.user_id == tx.user_id and cand.concept_key == norm_key:
                rule = cand
                break
        if rule is None:
            for cand in candidates:
                if cand.user_id is None and cand.concept_key == norm_key:
                    rule = cand
                    break
        if rule is None:
            for cand in candidates:
                if cand.concept_key == "*":
                    rule = cand
                    break

    if rule is not None:
        concept_account = rule.cuenta_contable
        pending_counter_account = rule.cuenta_contrapartida_pendiente
    else:
        default_code = "4.1.01.02" if tx_type == "INGRESO" else "5.2.01.03"
        concept_account = accounts_cache[default_code]
        pending_counter_account = accounts_cache[
            "1.1.03.01" if tx_type == "INGRESO" else "2.1.01.01"
        ]

    payment_method = getattr(tx, "payment_method", "BANCO") or "BANCO"
    payment_status = getattr(tx, "payment_status", "REALIZADO") or "REALIZADO"

    treasury_code = TREASURY_ACCOUNT_BY_METHOD.get(payment_method, "1.1.01.02")
    treasury_account = accounts_cache[treasury_code]

    if payment_status == "PENDIENTE":
        if pending_counter_account is not None:
            counter_account = pending_counter_account
        else:
            counter_account = accounts_cache[
                "1.1.03.01" if tx_type == "INGRESO" else "2.1.01.01"
            ]
    else:
        counter_account = treasury_account

    if tx_type == "INGRESO":
        # Ingreso: Entra Activo (Caja/Banco/Billetera o Deudores por Ventas) al DEBE,
        #          Sale cuenta de Ingresos al HABER.
        cuenta_debe = counter_account
        cuenta_haber = concept_account
    else:
        # Gasto / Egreso / CAPEX / Cancelación Pasivo:
        #          Imputa Gasto / Activo Bien de Uso / Baja Pasivo al DEBE,
        #          Sale Tesorería (Caja/Banco/Billetera) o nace Pasivo (Proveedores) al HABER.
        cuenta_debe = concept_account
        cuenta_haber = counter_account

    return cuenta_debe, cuenta_haber


def sync_transaction_journal_entry(
    tx,
    using="default",
    apps_registry=None,
    accounts_cache=None,
    rules_cache=None,
):
    """
    Crea o actualiza de forma atómica e idempotente el Asiento y los 2 renglones de
    AsientoDetalle (Partida Doble: Debe = Haber) correspondientes a una Transaction.
    Valida que el período contable no esté CERRADO y que las cuentas sean imputables.
    """
    if apps_registry is not None:
        Asiento = apps_registry.get_model("app", "Asiento")
        AsientoDetalle = apps_registry.get_model("app", "AsientoDetalle")
    else:
        from .models import Asiento, AsientoDetalle

    if isinstance(tx.date, str):
        fecha_devengado = date.fromisoformat(tx.date[:10])
    else:
        fecha_devengado = tx.date

    raw_op_date = getattr(tx, "payment_date", None) or fecha_devengado
    if isinstance(raw_op_date, str):
        fecha_operacion = date.fromisoformat(raw_op_date[:10])
    else:
        fecha_operacion = raw_op_date

    amount = Decimal(str(tx.amount)).quantize(
        Decimal("0.01"), rounding=ROUND_HALF_UP
    )
    if amount <= Decimal("0.00"):
        raise ValidationError("El importe del asiento debe ser mayor a cero.")

    with db_transaction.atomic(using=using):
        periodo = get_or_create_accounting_period(
            tx.user_id,
            fecha_devengado,
            using=using,
            apps_registry=apps_registry,
        )
        if periodo.estado == "CERRADO":
            raise ValidationError(
                f"No se pueden registrar o modificar asientos en el período {periodo.anio}-{periodo.mes:02d} porque está CERRADO."
            )

        cuenta_debe, cuenta_haber = resolve_double_entry_accounts(
            tx,
            using=using,
            apps_registry=apps_registry,
            accounts_cache=accounts_cache,
            rules_cache=rules_cache,
        )

        if not cuenta_debe.es_imputable or not cuenta_haber.es_imputable:
            raise ValidationError(
                "El asiento contiene cuentas agrupadoras que no son imputables."
            )

        existing_asiento = (
            Asiento.objects.using(using)
            .filter(transaction_id=tx.id)
            .first()
        )
        descripcion = f"{tx.concept}" + (f" — {tx.detail}" if tx.detail else "")

        if existing_asiento is None:
            max_num = (
                Asiento.objects.using(using)
                .filter(user_id=tx.user_id)
                .aggregate(m=Max("numero_asiento"))["m"]
                or 0
            )
            asiento = Asiento.objects.using(using).create(
                user_id=tx.user_id,
                transaction_id=tx.id,
                vertical_id=tx.vertical_id,
                cliente_id=tx.client_id,
                numero_asiento=max_num + 1,
                periodo_id=periodo.id,
                fecha_devengado=fecha_devengado,
                fecha_operacion=fecha_operacion,
                origen_carga="INGESTA_SIMPLE",
                descripcion=descripcion,
                estado="CONFIRMADO",
            )
        else:
            asiento = existing_asiento
            asiento.vertical_id = tx.vertical_id
            asiento.cliente_id = tx.client_id
            asiento.periodo_id = periodo.id
            asiento.fecha_devengado = fecha_devengado
            asiento.fecha_operacion = fecha_operacion
            asiento.descripcion = descripcion
            asiento.estado = "CONFIRMADO"
            asiento.save(using=using)
            AsientoDetalle.objects.using(using).filter(
                asiento_id=asiento.id
            ).delete()

        currency = getattr(tx, "currency", "ARS") or "ARS"
        line_detail = (tx.detail or tx.concept or "")[:200]

        AsientoDetalle.objects.using(using).bulk_create(
            [
                AsientoDetalle(
                    asiento_id=asiento.id,
                    renglon=1,
                    cuenta_id=cuenta_debe.id,
                    debe=amount,
                    haber=Decimal("0.00"),
                    moneda=currency,
                    tipo_cambio=Decimal("1.000000"),
                    importe_moneda_orig=amount,
                    detalle_linea=line_detail,
                ),
                AsientoDetalle(
                    asiento_id=asiento.id,
                    renglon=2,
                    cuenta_id=cuenta_haber.id,
                    debe=Decimal("0.00"),
                    haber=amount,
                    moneda=currency,
                    tipo_cambio=Decimal("1.000000"),
                    importe_moneda_orig=amount,
                    detalle_linea=line_detail,
                ),
            ]
        )

        # Verificación estricta de Partida Doble (Suma Debe == Suma Haber)
        totals = (
            AsientoDetalle.objects.using(using)
            .filter(asiento_id=asiento.id)
            .aggregate(total_debe=Sum("debe"), total_haber=Sum("haber"))
        )
        t_debe = totals["total_debe"] or Decimal("0.00")
        t_haber = totals["total_haber"] or Decimal("0.00")
        if t_debe <= Decimal("0.00") or t_debe != t_haber:
            raise ValidationError(
                f"Asiento #{asiento.numero_asiento} desbalanceado: Debe={t_debe}, Haber={t_haber}."
            )

        return asiento


def sync_transactions_batch(transactions, using="default", apps_registry=None):
    """
    Sincroniza en lote una colección de instancias de Transaction con sus asientos contables,
    precargando en memoria el Plan de Cuentas y las Reglas de Mapeo para minimizar consultas SQL.
    """
    if not transactions:
        return []

    if apps_registry is not None:
        PlanCuentas = apps_registry.get_model("app", "PlanCuentas")
        ReglaMapeoContable = apps_registry.get_model("app", "ReglaMapeoContable")
    else:
        from .models import PlanCuentas, ReglaMapeoContable

    accounts_cache = {
        a.codigo: a for a in PlanCuentas.objects.using(using).all()
    }
    if not accounts_cache:
        accounts_cache = ensure_base_chart_and_rules(
            using=using, apps_registry=apps_registry
        )

    rules_qs = (
        ReglaMapeoContable.objects.using(using)
        .select_related("cuenta_contable", "cuenta_contrapartida_pendiente")
        .filter(activa=True)
    )
    rules_cache = {
        (r.user_id, r.transaction_type, r.concept_key): r for r in rules_qs
    }
    if not rules_cache:
        ensure_base_chart_and_rules(using=using, apps_registry=apps_registry)
        rules_qs = (
            ReglaMapeoContable.objects.using(using)
            .select_related("cuenta_contable", "cuenta_contrapartida_pendiente")
            .filter(activa=True)
        )
        rules_cache = {
            (r.user_id, r.transaction_type, r.concept_key): r for r in rules_qs
        }

    created_asientos = []
    with db_transaction.atomic(using=using):
        for tx in transactions:
            if not tx.pk:
                continue
            asiento = sync_transaction_journal_entry(
                tx,
                using=using,
                apps_registry=apps_registry,
                accounts_cache=accounts_cache,
                rules_cache=rules_cache,
            )
            created_asientos.append(asiento)
    return created_asientos
