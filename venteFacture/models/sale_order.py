from odoo import models, api, _
from datetime import date
from dateutil.relativedelta import relativedelta
import logging
_logger = logging.getLogger(__name__)


class SaleMoveHeritfacture(models.Model):
    _inherit = 'sale.order'

    def _maintenance_contrats_lies(self):
        """Contrats (dossiers) auxquels est rattachée cette commande de maintenance :
        via sale_connect (bons préparés / premier bon) ou via le 1er matériel du bon
        (bons issus des relevés de compteurs)."""
        self.ensure_one()
        contrats = self.env['sale.order']
        if self.sale_connect:
            contrats |= self.sale_connect
        if self.sale_commande_fleet_ids and self.sale_commande_fleet_ids[0].fleet_id.fleet_devis_id:
            contrats |= self.sale_commande_fleet_ids[0].fleet_id.fleet_devis_id
        return contrats

    def _maintenance_preparer_lignes(self):
        self.ensure_one()
        invoice_lines = []
        for line in self.order_line:
            if line.display_type:
                invoice_lines.append((0, 0, {
                    'name': line.name,
                    'display_type': line.display_type,
                }))
            else:
                invoice_lines.append((0, 0, {
                    'tax_ids': line.tax_id,
                    'name': line.name,
                    'price_unit': line.price_unit,
                    'quantity': line.product_uom_qty,
                    'product_id': line.product_id.id,
                    'product_uom_id': line.product_uom.id,
                    'sale_line_ids': [(6, 0, [line.id])],
                }))
        return invoice_lines

    @api.model
    def create_invoice_from_sale_order(self):
        SaleOrder = self.env['sale.order']
        today = date.today()

        contrats = SaleOrder.search([
            ('sale_park', '=', True),
            ('company_id', '=', self.env.company.id),
            ('sale_date_Facture', '!=', False),
            ('sale_periode', 'in', [1, 3]),
        ])
        commandes_a_facturer = SaleOrder.search([
            ('company_id', '=', self.env.company.id),
            ('sale_maintnance', '=', True),
            ('invoice_status', '=', 'to invoice'),
            ('sale_bon_facture_ok', '=', False),
        ])

        # 1) Index commande -> contrats, calculé une seule fois
        #    (avant : boucle contrats x commandes à chaque passage)
        commandes_par_contrat = {}
        for so in commandes_a_facturer:
            for contrat in so._maintenance_contrats_lies():
                commandes_par_contrat.setdefault(contrat.id, SaleOrder)
                commandes_par_contrat[contrat.id] |= so

        # 2) Factures déjà existantes : 1 seule recherche au lieu d'une par commande
        origines_deja_facturees = set(self.env['account.move'].search([
            ('move_type', '=', 'out_invoice'),
            ('acount_maintnance', '=', True),
            ('invoice_origin', 'in', commandes_a_facturer.mapped('name')),
        ]).mapped('invoice_origin'))

        deja_traitees = SaleOrder
        total_invoices = 0

        for contrat in contrats:
            new_date = contrat.sale_date_Facture + relativedelta(months=contrat.sale_periode)
            if new_date > today:
                continue
            contrat.sale_date_Facture = new_date

            commandes = commandes_par_contrat.get(contrat.id, SaleOrder) - deja_traitees
            if not commandes:
                continue
            deja_traitees |= commandes

            deja_facturees = commandes.filtered(lambda s: s.name in origines_deja_facturees)
            if deja_facturees:
                deja_facturees.write({'invoice_status': 'invoiced', 'sale_bon_facture_ok': True})
            commandes -= deja_facturees
            if not commandes:
                continue

            # 3) ANTI-DOUBLON : une seule facture par contrat et par période.
            #    S'il reste plusieurs bons en attente pour le même contrat (ex. un bon
            #    d'un relevé précédent jamais facturé), on ne facture que le plus récent
            #    et on écarte les autres en le signalant, au lieu de tout facturer.
            commandes = commandes.sorted(lambda s: (s.create_date, s.id), reverse=True)
            a_facturer, ecartees = commandes[:1], commandes[1:]
            if ecartees:
                msg = _(
                    "Facturation maintenance : %(nb)s bon(s) en attente en double pour ce "
                    "dossier (%(bons)s). Seul %(garde)s a été facturé ; les autres ont été "
                    "écartés et sont à vérifier puis annuler."
                ) % {
                    'nb': len(ecartees),
                    'bons': ', '.join(ecartees.mapped('name')),
                    'garde': a_facturer.name,
                }
                contrat.message_post(body=msg)
                for so in ecartees:
                    so.message_post(body=_(
                        "Bon écarté de la facturation automatique : doublon de %s pour le "
                        "dossier %s. À vérifier puis annuler."
                    ) % (a_facturer.name, contrat.sale_dossier or contrat.name))
                # sortis des prochains passages pour ne pas être refacturés plus tard
                ecartees.write({'sale_bon_facture_ok': True})

            self.env['account.move'].create({
                'ref': a_facturer.client_order_ref,
                'move_type': 'out_invoice',
                'invoice_origin': a_facturer.name,
                'invoice_user_id': a_facturer.user_id.id,
                'partner_id': a_facturer.partner_id.id,
                'invoice_line_ids': a_facturer._maintenance_preparer_lignes(),
                'acount_maintnance': True,
            })
            a_facturer.write({'invoice_status': 'invoiced', 'sale_bon_facture_ok': True})
            total_invoices += 1

        _logger.info("Facturation maintenance : %s facture(s) créée(s).", total_invoices)
        return total_invoices
