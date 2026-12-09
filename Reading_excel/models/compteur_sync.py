# -*- coding: utf-8 -*-
"""Répercussion automatique d'une correction de relevé de compteur.

Quand on modifie la valeur d'un relevé (compteurnoirmodel / compteurcoleurmodel),
on met à jour :
  1. la fiche matériel (compteur avant/après, pages à facturer, supplément) ;
  2. la copie des pages enregistrée sur la commande de maintenance
     (listboncommandefleet), utilisée par l'impression de la facture ;
  3. la ligne « copies supplémentaires » de la commande de maintenance ;
  4. la même ligne sur la ou les factures encore en brouillon.
Si la facture est déjà comptabilisée, seule la fiche matériel est corrigée
(pour la prochaine période) : la commande et la facture ne bougent pas et un
message est posté dans l'historique de la facture pour signaler l'écart.
"""
from markupsafe import Markup

from odoo import models, _
from odoo.fields import Command


# Paramètres par couleur : (champ relevé, suffixe fiche, forfait fiche,
#   champ supplément fiche, forfait contrat, forfait signé contrat,
#   produit sup. avec forfait, produit sans forfait, libellé)
_CONFIG = {
    'noir': {
        'field': 'compteur_Noir',
        'after': 'comp_noir_after',
        'before': 'comp_noir_before',
        'diff': 'comp_noir_diff',
        'supp': 'noir_supp',
        'fleet_forfait': 'fleet_forfait_nb',
        'so_forfait': 'sale_forfait_actuel_nb',
        'so_forfait_signe': 'sale_forfait_signe_nb',
        'product_sup': 'cout_copie_noires_sup',
        'product_sans_f': 'copie_noires_sans_f',
        'history': 'compteurnoirmodel',
        'label': 'noir',
    },
    'couleur': {
        'field': 'compteur_Couleur',
        'after': 'comp_couleur_after',
        'before': 'comp_couleur_before',
        'diff': 'comp_couleur_diff',
        'supp': 'couleur_supp',
        'fleet_forfait': 'fleet_forfait_couleur',
        'so_forfait': 'sale_forfait_actuel_col',
        'so_forfait_signe': 'sale_forfait_signe_col',
        'product_sup': 'cout_copie_coleurs_sup',
        'product_sans_f': 'copie_coleurs_sans_f',
        'history': 'compteurcoleurmodel',
        'label': 'couleur',
    },
}


class CompteurSyncMixin(models.AbstractModel):
    _name = 'compteur.sync.mixin'
    _description = 'Synchronisation des corrections de compteur'

    _compteur_kind = None  # 'noir' ou 'couleur', défini dans les modèles concrets

    def write(self, vals):
        cfg = _CONFIG.get(self._compteur_kind)
        if not cfg or cfg['field'] not in vals or self.env.context.get('skip_compteur_sync'):
            return super().write(vals)
        anciennes = {rec.id: rec[cfg['field']] for rec in self}
        res = super().write(vals)
        for rec in self:
            if rec.fleet_id and anciennes[rec.id] != rec[cfg['field']]:
                rec._sync_correction_compteur(cfg, anciennes[rec.id])
        return res

    # ------------------------------------------------------------------
    def _sync_correction_compteur(self, cfg, ancienne_valeur):
        self.ensure_one()
        # sudo : la personne qui corrige un relevé n'a pas forcément les droits comptables
        self = self.sudo()
        fleet = self.fleet_id
        releves = self.env[cfg['history']].search(
            [('fleet_id', '=', fleet.id)], order='create_date desc, id desc', limit=2)
        if self == releves[:1]:
            # Dernier relevé : c'est le compteur « après »
            fleet[cfg['after']] = self[cfg['field']]
        elif len(releves) > 1 and self == releves[1]:
            # Relevé précédent : c'est le compteur « avant » de la période en cours
            fleet[cfg['before']] = self[cfg['field']]
        else:
            # Relevé ancien : périodes déjà facturées, on ne recalcule rien
            fleet.message_post(body=_(
                "Relevé %(label)s du %(date)s corrigé (%(old)s → %(new)s). Ce relevé ne "
                "concerne pas la dernière période : aucune facture n'a été recalculée.",
                label=cfg['label'], date=self.create_date.date(),
                old=ancienne_valeur, new=self[cfg['field']]))
            return

        diff = fleet[cfg['after']] - fleet[cfg['before']]
        fleet[cfg['diff']] = diff
        fleet[cfg['supp']] = max(diff - fleet[cfg['fleet_forfait']], 0)
        fleet.message_post(body=_(
            "Relevé %(label)s corrigé : %(old)s → %(new)s. Pages %(label)s à facturer : %(diff)s.",
            label=cfg['label'], old=ancienne_valeur, new=self[cfg['field']], diff=diff))

        # La période en cours a-t-elle déjà été transformée en commande de maintenance ?
        if 'listboncommandefleet' not in self.env:
            return
        dernier_releve = releves[:1]
        bon = self.env['listboncommandefleet'].search([
            ('fleet_id', '=', fleet.id),
            ('create_date', '>=', dernier_releve.create_date),
        ], order='id desc', limit=1)
        if bon:
            self._sync_commande_et_factures(cfg, bon, diff)

    # ------------------------------------------------------------------
    def _sync_commande_et_factures(self, cfg, bon, diff):
        commande = bon.devis_id
        contrat = bon.fleet_id.fleet_devis_id
        if not commande or not contrat:
            bon[cfg['diff']] = diff
            return

        # Facture déjà comptabilisée : on ne touche ni à la commande ni à la facture,
        # sinon la commande afficherait moins que ce qui a été facturé.
        factures = commande.invoice_ids.filtered(lambda m: m.move_type == 'out_invoice')
        comptabilisees = factures.filtered(lambda m: m.state == 'posted')
        if comptabilisees:
            for move in comptabilisees:
                move.message_post(body=Markup('<b>%s</b>') % _(
                    "Attention : le relevé %(label)s du matériel %(fleet)s a été corrigé "
                    "après comptabilisation de cette facture (pages %(label)s : %(old)s → %(new)s). "
                    "La facture n'a pas été modifiée : remettez-la en brouillon puis "
                    "réenregistrez le relevé, ou faites un avoir.",
                    label=cfg['label'], fleet=bon.fleet_id.display_name,
                    old=bon[cfg['diff']], new=diff))
            return
        bon[cfg['diff']] = diff

        # Pages totales du dossier dans cette commande, moins le forfait du contrat
        bons_dossier = commande.sale_commande_fleet_ids.filtered(
            lambda b: b.fleet_id.fleet_devis_id == contrat)
        total = sum(bons_dossier.mapped(cfg['diff']))
        qte_sup = max(total - (contrat[cfg['so_forfait']] or 0), 0)

        produit = contrat[cfg['product_sup']] if contrat[cfg['so_forfait_signe']] \
            else contrat[cfg['product_sans_f']]
        ligne_cmd = self._trouver_ligne_dossier(commande, contrat, produit)
        if not ligne_cmd:
            if qte_sup:
                commande.message_post(body=_(
                    "Correction de compteur %(label)s : %(qte)s copies supplémentaires sont "
                    "désormais dues pour le dossier N°%(dossier)s, mais la commande n'a pas de "
                    "ligne « %(produit)s ». Ajoutez-la à la main sur la commande et la facture.",
                    label=cfg['label'], qte=qte_sup, dossier=contrat.sale_dossier,
                    produit=produit.display_name))
            return

        ancienne_qte = int(ligne_cmd.product_uom_qty)
        if ancienne_qte == qte_sup:
            return
        ligne_cmd.product_uom_qty = qte_sup

        lignes_facture = self.env['account.move.line'].search([
            ('sale_line_ids', 'in', ligne_cmd.ids),
            ('move_id.move_type', '=', 'out_invoice'),
            ('move_id.state', '=', 'draft'),
        ])
        for move in lignes_facture.move_id:
            lignes = lignes_facture.filtered(lambda l: l.move_id == move)
            move.write({'invoice_line_ids': [
                Command.update(l.id, {'quantity': qte_sup}) for l in lignes]})
            move.message_post(body=_(
                "Correction de compteur %(label)s : « %(produit)s » passe de %(old)s à "
                "%(new)s. Pensez à renvoyer la facture au client si elle avait déjà été envoyée.",
                label=cfg['label'], produit=produit.display_name,
                old=ancienne_qte, new=qte_sup))

    def _trouver_ligne_dossier(self, commande, contrat, produit):
        """Ligne du produit située sous la section « Dossier N°… » du contrat."""
        section_dossier = "Dossier N°%s" % contrat.sale_dossier
        dans_section = False
        for ligne in commande.order_line.sorted(lambda l: (l.sequence, l.id)):
            if ligne.display_type == 'line_section':
                dans_section = ligne.name == section_dossier
            elif dans_section and ligne.product_id == produit:
                return ligne
        # Commande sans section correspondante : ligne unique du produit
        lignes = commande.order_line.filtered(lambda l: l.product_id == produit)
        return lignes if len(lignes) == 1 else False


class CompteurNoirSync(models.Model):
    _name = 'compteurnoirmodel'
    _inherit = ['compteurnoirmodel', 'compteur.sync.mixin']
    _compteur_kind = 'noir'


class CompteurCouleurSync(models.Model):
    _name = 'compteurcoleurmodel'
    _inherit = ['compteurcoleurmodel', 'compteur.sync.mixin']
    _compteur_kind = 'couleur'
