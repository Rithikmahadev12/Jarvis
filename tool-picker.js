// Sends the model only the tools a message could need. No match = plain chat.
// TOOL_PICKER=0 restores the old send-everything behaviour.
const GROUPS = [
  [/\b(timer|remind(er)?s?|agenda|schedule|alarm|wake me|countdown)\b/i,
    "set_timer set_reminder set_conditional_reminder cancel_reminder get_agenda"],
  [/\b(calendar|appointments?|meetings?|events?|agenda)\b/i, "get_calendar get_agenda"],
  [/\b(e-?mails?|inbox|gmail|mail|verification code)\b/i, "check_email read_email create_agent_email check_agent_email"],
  [/\b(weather|forecast|temperature|rain(ing)?|snow(ing)?|umbrella|how (hot|cold))\b/i, "get_weather"],
  [/\b(news|headlines)\b/i, "get_news"],
  [/\b(play|song|music|spotify|youtube|playlist)\b/i, "play_music set_music_platform"],
  [/\b(research|look (it |that |this )?up|look into|search|google)\b/i, "open_research"],
  [/\b(look ?up|find (info|accounts)|osint|who is)\b/i, "lookup_accounts set_osint_tier"],
  [/\b(website|url|link|go to|open|launch)\b|\b\w+\.(com|org|net|io|ai|dev)\b/i, "open_url open_on_computer"],
  [/\b(open|launch|type|my (pc|computer|laptop)|disk|storage|terminal|command|vs ?code|notepad|chrome)\b/i,
    "open_on_computer check_disk_space run_computer_command type_text"],
  [/\b(virus(es)?|malware|threats?|security scan|scan my|suspicious|neutrali[sz]e)\b/i, "scan_for_threats neutralize_threat"],
  [/\b(your (pc|computer|desktop)|sandbox|close (the |all )?pcs?|run (this |the )?(code|script|project))\b/i,
    "show_pc close_pc close_all_pcs run_in_sandbox"],
  [/\bfeatures?\b/i, "add_feature run_feature list_features delete_feature"],
  [/\b(lights?|lamp|fan|thermostat|plug|tv|smart home|turn (on|off)|switch (on|off))\b/i, "control_home"],
  [/\bcamera\b/i, "show_camera hide_camera"],
  [/\b(record(ing)?|clip)\b/i, "start_recording stop_recording clip_recording"],
  [/\b(screen|what (am i|i'?m) looking at)\b/i, "read_screen"],
  [/\b(mute|unmute|be quiet|shut up|stop talking|speak again)\b/i, "mute_jarvis unmute_jarvis"],
  [/\b(tired|exhausted|burn(ed|t) out|worn out|need a break)\b/i, "trigger_break"],
  [/\bboards?\b/i, "make_board show_board list_boards forget_board"],
  [/\b(build mode|cad|3d model)\b/i, "open_build_mode"],
  [/\b(my (user)?name|username|call me)\b/i, "change_username"],
  [/\b(call|phone|teams|zoom|meet|message|text|pin code)\b/i,
    "call_on_teams message_on_teams join_teams_meeting call_business_appointment confirm_phone_appointment set_phone_code get_phone_status"],
  [/\b(wallet|solana|sol|usdc|crypto|private key|send \d)/i,
    "send_crypto add_wallet_destination wallet_limits get_wallet_address get_wallet_private_key refresh_owner_wallet check_wallet_balance generate_solana_wallet"],
  [/\b(bount(y|ies)|superteam|github|earn(ing|ings)?|make money|claim code|pull request)\b/i,
    "get_superteam_claim_code record_superteam_win scan_github_bounties list_bounty_candidates approve_bounty_candidate reject_bounty_candidate check_bounty_replies code_bounty_candidate find_ways_to_earn earn_status improve_earning"],
  [/\b(outreach|pitch|business(es)?|leads?)\b/i,
    "queue_business_outreach find_businesses_for_outreach run_outreach_queue pitch_business_website build_and_deliver_website save_business_client"],
  [/\b(ads?|ad video|campaign)\b/i, "save_business_client create_business_ad_video check_ad_campaign_status"],
  [/\b(websites?|revamp|previews?|payment link|deliver the site|that site)\b/i,
    "build_website download_website run_website_revamp approve_revamp_outreach revamp_status send_revamp_payment_link deliver_revamp_site build_and_deliver_website"],
];

// Short replies like "yes send it" only make sense against the turn before.
const FOLLOW_UP = /^\W*(yes|yeah|yep|ok(ay)?|sure|do it|go ahead|send it|confirm|cancel|no|skip|stop it|the (first|second|third|last)|read|that one|the one)\b/i;

function match(text, names) {
  for (const [re, list] of GROUPS) if (re.test(text)) for (const n of list.split(" ")) names.add(n);
}

function pickTools(tools, message, history = []) {
  if (process.env.TOOL_PICKER === "0") return tools;
  const text = String(message || "");
  const names = new Set();
  match(text, names);
  if (!names.size && text.length < 60 && FOLLOW_UP.test(text)) {
    for (const turn of history.slice(-2)) match(String(turn.content || "").slice(0, 400), names);
  }
  return tools.filter(t => names.has(t.function.name));
}

module.exports = { pickTools, GROUPS };
