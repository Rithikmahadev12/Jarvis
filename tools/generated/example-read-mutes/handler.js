"use strict";
// Reference module: proves the registry pipeline end to end.
const mutes = require("../../../mutes");

module.exports = async function handler() {
  return { reply: mutes.describe(), intent: "mutes" };
};
