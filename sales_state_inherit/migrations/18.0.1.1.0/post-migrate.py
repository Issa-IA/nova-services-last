from odoo import SUPERUSER_ID, api


def migrate(cr, version):
    """Rattrapage unique : remet au bon statut les commandes existantes
    (celles restées en « Validé » alors qu'elles sont facturées, et l'inverse)."""
    # Sans trace dans l'historique : évite une ligne « Validé → Facturé »
    # datée du jour de la mise à jour sur chaque commande rattrapée.
    env = api.Environment(cr, SUPERUSER_ID, {'tracking_disable': True})
    orders = env['sale.order'].search([('state', 'in', ('sale', 'invoiced'))])
    orders._update_invoiced_state()
