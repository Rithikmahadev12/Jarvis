'use strict';
/**
 * earn/guardrails.js — what Jarvis may spend on its own initiative.
 *
 * Two hard rules:
 *   1. A per-run cap (default 0.02 SOL) so a loop can't drain the wallet.
 *   2. A fee reserve that must stay behind (default 0.01 SOL) so a payout is
 *      still withdrawable afterwards.
 * Past the cap it stops and asks instead of guessing.
 */

const DEFAULTS = { capSol: 0.02, reserveSol: 0.01 };

function limits(env = process.env) {
  return {
    capSol: Number(env.EARN_CAP_SOL ?? DEFAULTS.capSol),
    reserveSol: Number(env.EARN_RESERVE_SOL ?? DEFAULTS.reserveSol),
  };
}

/** @param {{ spentSol?: number, balanceSol?: number|null }} state */
function check(state = {}, env = process.env) {
  const { capSol, reserveSol } = limits(env);
  const spent = Number(state.spentSol || 0);
  const balance = state.balanceSol;

  if (spent + reserveSol > capSol) {
    return { ok: false, why: `reserve ${reserveSol} SOL alone breaks the ${capSol} SOL cap`, capSol, reserveSol, spentSol: spent };
  }
  if (balance === null || balance === undefined) {
    return { ok: true, why: 'balance unknown — read-only work only', capSol, reserveSol, spentSol: spent, readOnly: true };
  }
  const headroom = Math.min(capSol - spent, balance - reserveSol);
  if (headroom <= 0) {
    return { ok: false, why: balance - reserveSol <= 0 ? 'wallet at or below the fee reserve' : 'run cap reached', capSol, reserveSol, spentSol: spent };
  }
  return { ok: true, headroomSol: headroom, capSol, reserveSol, spentSol: spent };
}

module.exports = { check, limits, DEFAULTS };
