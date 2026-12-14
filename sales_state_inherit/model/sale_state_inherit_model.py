from odoo import api, fields, models


class SaleStateHerit(models.Model):
    _inherit = 'sale.order'

    state = fields.Selection(
        selection_add=[('invoiced', 'Facturé')],
        ondelete={'invoiced': lambda orders: orders.write({'state': 'sale'})},
    )

    def _has_posted_customer_invoice(self):
        """Vrai si la commande a au moins une facture client validée
        (hors brouillon, annulée ou entièrement extournée)."""
        self.ensure_one()
        return any(
            move.move_type == 'out_invoice'
            and move.state == 'posted'
            and move.payment_state != 'reversed'
            for move in self.invoice_ids
        )

    def _update_invoiced_state(self):
        """Passe la commande en « Facturé » quand elle a une facture validée
        et qu'il ne reste rien à facturer ; la repasse en « Validé » si plus
        aucune facture validée n'existe. Fonctionne même si la commande est
        verrouillée."""
        for order in self.sudo():
            if order.state not in ('sale', 'invoiced'):
                continue
            has_invoice = order._has_posted_customer_invoice()
            if order.state == 'sale' and has_invoice and order.invoice_status != 'to invoice':
                order.state = 'invoiced'
            elif order.state == 'invoiced' and not has_invoice:
                order.state = 'sale'


class AccountMove(models.Model):
    _inherit = 'account.move'

    def _get_linked_sale_orders(self):
        return self.sudo().invoice_line_ids.sale_line_ids.order_id

    def _post(self, soft=True):
        posted = super()._post(soft=soft)
        posted._get_linked_sale_orders()._update_invoiced_state()
        return posted

    def button_draft(self):
        orders = self._get_linked_sale_orders()
        res = super().button_draft()
        orders._update_invoiced_state()
        return res

    def button_cancel(self):
        orders = self._get_linked_sale_orders()
        res = super().button_cancel()
        orders._update_invoiced_state()
        return res
