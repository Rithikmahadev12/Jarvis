"use strict";
const mutes = require("../../../mutes");

module.exports = async function selftest() {
  if (!Array.isArray(mutes.list())) throw new Error("list() did not return an array");
  if (typeof mutes.describe() !== "string") throw new Error("describe() did not return a string");
  const p = mutes.parse("don't text me about the earn report anymore");
  if (!p || p.id !== "earn-weekly") throw new Error("parser broke on a known phrase");
  return true;
};
