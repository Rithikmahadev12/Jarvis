"use strict";
/**
 * gev/config.js — every knob the God's Eye View host reads, in one place.
 *
 * GEV_URL set means somebody already runs one and Jarvis must not fight it.
 * GEV_ENABLED=0 means never host it at all. Everything else has a default
 * that works with no configuration.
 */

const path = require("path");

const DATA = path.join(__dirname, "..", "data");

const externalUrl = () => String(process.env.GEV_URL || "").replace(/\/+$/, "");
const external    = () => !!externalUrl();
const enabled     = () => process.env.GEV_ENABLED !== "0";
const keyed       = () => !!process.env.GOOGLE_MAPS_SERVER_API_KEY;

const dir       = () => process.env.GEV_DIR || path.join(DATA, "gev");
const statePath = (o = {}) => o.stateFile || process.env.GEV_STATE || path.join(DATA, "gev-host.json");
const cloneUrl  = () => process.env.GEV_CLONE_URL || "https://github.com/bilawalsidhu/gods-eye-view.git";

const healthPath = () => process.env.GEV_HEALTH_PATH || "/health";
const bootMs     = () => Number(process.env.GEV_BOOT_MS) || 90000;
const idleMs     = () => (process.env.GEV_IDLE_MS != null ? Number(process.env.GEV_IDLE_MS) : 300000);
const backoffMs  = (n) => Math.min(8000, 500 * 2 ** n);

module.exports = { DATA, externalUrl, external, enabled, keyed, dir, statePath, cloneUrl, healthPath, bootMs, idleMs, backoffMs };
