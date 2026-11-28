"""
Comando de gestión idempotente para sembrar el Plan de Cuentas base,
normalizar conceptos ambiguos y sincronizar todas las transacciones con sus
asientos contables de partida doble (Debe = Haber).
Uso en local o EC2:
    docker compose exec web python manage.py sync_accounting
"""

from django.core.management.base import BaseCommand
from django.db import transaction

from app.accounting import (
    ensure_base_chart_and_rules,
    infer_normalized_concept_from_detail,
    sync_transaction_journal_entry,
)
from app.models import Asiento, ReglaMapeoContable, Transaction


class Command(BaseCommand):
    help = (
        "Siembra el Plan de Cuentas y Reglas de Mapeo base, normaliza conceptos "
        "históricos ambiguos y sincroniza todos los Asientos Contables de Partida Doble."
    )

    def handle(self, *args, **options):
        with transaction.atomic():
            accounts_cache = ensure_base_chart_and_rules()
            rules_qs = ReglaMapeoContable.objects.select_related(
                "cuenta_contable", "cuenta_contrapartida_pendiente"
            ).filter(activa=True)
            rules_cache = {
                (r.user_id, r.transaction_type, r.concept_key): r
                for r in rules_qs
            }

            tx_qs = Transaction.objects.all().order_by("date", "id")
            synced_count = 0
            normalized_count = 0

            for tx in tx_qs.iterator(chunk_size=200):
                inferred = infer_normalized_concept_from_detail(
                    tx.concept, tx.detail, tx.transaction_type
                )
                updates = {}
                if inferred and inferred != tx.concept:
                    tx.concept = inferred
                    updates["concept"] = inferred
                    normalized_count += 1
                if not tx.payment_method:
                    tx.payment_method = Transaction.PaymentMethod.BANK
                    updates["payment_method"] = tx.payment_method
                if not tx.payment_status:
                    tx.payment_status = Transaction.PaymentStatus.PAID
                    updates["payment_status"] = tx.payment_status
                if (
                    tx.payment_status == Transaction.PaymentStatus.PAID
                    and tx.payment_date is None
                ):
                    tx.payment_date = tx.date
                    updates["payment_date"] = tx.payment_date

                if updates:
                    Transaction.objects.filter(pk=tx.pk).update(**updates)

                sync_transaction_journal_entry(
                    tx,
                    accounts_cache=accounts_cache,
                    rules_cache=rules_cache,
                )
                synced_count += 1

        total_asientos = Asiento.objects.count()
        self.stdout.write(
            self.style.SUCCESS(
                f"Sincronización contable completada: {len(accounts_cache)} cuentas activas, "
                f"{synced_count} transacciones sincronizadas, {normalized_count} conceptos normalizados, "
                f"{total_asientos} asientos confirmados en total."
            )
        )
