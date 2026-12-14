from odoo import SUPERUSER_ID, api


def migrate(cr, version):
    """Rattrapage unique : remet au bon statut les commandes existantes
    (celles restées en « Validé » alors qu'elles sont facturées, et l'inverse)."""
    env = api.Environment(cr, SUPERUSER_ID, {})
    orders = env['sale.order'].search([('state', 'in', ('sale', 'invoiced'))])
    orders._update_invoiced_state()
