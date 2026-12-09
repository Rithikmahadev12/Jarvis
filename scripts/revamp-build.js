name: Website Revamp - Build Previews

# Started three ways:
#   1. on command  - "run website outreach" to the cat/web app
#   2. on schedule - weekdays 14:00 UTC (about 9-10am US Eastern), ONLY when the repo variable
#                    REVAMP_AUTO is set to "true" (Settings > Secrets and variables > Actions > Variables)
#   3. by hand     - Actions tab > Run workflow
# Finds businesses with weak websites, builds + deploys a preview for each, then WhatsApps you.
# It sends NOTHING to any business. That only happens after you reply "yes <code>".

on:
  schedule:
    - cron: "0 14 * * 1-5"
  workflow_dispatch:
    inputs:
      industry:
        description: "Business type (blank = REVAMP_DEFAULT_INDUSTRY)"
        required: false
        default: ""
      city:
        description: "City to search (blank = REVAMP_DEFAULT_CITY)"
        required: false
        default: ""
      count:
        description: "How many previews to build (blank = REVAMP_BATCH_SIZE)"
        required: false
        default: ""

concurrency:
  group: revamp-build
  cancel-in-progress: false

jobs:
  revamp-build:
    # Scheduled runs are off until you create the repo variable REVAMP_AUTO = true.
    if: github.event_name != 'schedule' || vars.REVAMP_AUTO == 'true'
    runs-on: ubuntu-latest
    timeout-minutes: 45
    steps:
      - name: Checkout repo
        uses: actions/checkout@v4

      - name: Set up Node
        uses: actions/setup-node@v4
        with:
          node-version: "22"

      - name: Install dependencies
        run: npm install --omit=dev

      - name: Build previews
        env:
          REVAMP_INDUSTRY: ${{ github.event.inputs.industry }}
          REVAMP_CITY:     ${{ github.event.inputs.city }}
          REVAMP_COUNT:    ${{ github.event.inputs.count }}
          REVAMP_TRIGGER:  ${{ github.event_name }}
          REVAMP_AUTO_COUNT:  ${{ vars.REVAMP_AUTO_COUNT }}
          REVAMP_MAX_WAITING: ${{ vars.REVAMP_MAX_WAITING }}
          # shared state + sender identity
          B2_ENDPOINT:   ${{ secrets.B2_ENDPOINT }}
          B2_BUCKET:     ${{ secrets.B2_BUCKET }}
          B2_KEY_ID:     ${{ secrets.B2_KEY_ID }}
          B2_APP_KEY:    ${{ secrets.B2_APP_KEY }}
          AGENTMAIL_API_KEY: ${{ secrets.AGENTMAIL_API_KEY }}
          AGENTMAIL_DOMAIN:  ${{ secrets.AGENTMAIL_DOMAIN }}
          WHATSAPP_OWNER_API_KEY: ${{ secrets.WHATSAPP_OWNER_API_KEY }}
          WHATSAPP_USER_ID:       ${{ secrets.WHATSAPP_USER_ID }}
          # scouting + hosting
          FIRECRAWL_API_KEY: ${{ secrets.FIRECRAWL_API_KEY }}
          VERCEL_TOKEN:      ${{ secrets.VERCEL_TOKEN }}
          VERCEL_TEAM_ID:    ${{ secrets.VERCEL_TEAM_ID }}
          VERCEL_TOKEN2:     ${{ secrets.VERCEL_TOKEN2 }}
          VERCEL_TEAM_ID2:   ${{ secrets.VERCEL_TEAM_ID2 }}
          VERCEL_TOKEN3:     ${{ secrets.VERCEL_TOKEN3 }}
          VERCEL_TEAM_ID3:   ${{ secrets.VERCEL_TEAM_ID3 }}
          VERCEL_TOKEN4:     ${{ secrets.VERCEL_TOKEN4 }}
          VERCEL_TEAM_ID4:   ${{ secrets.VERCEL_TEAM_ID4 }}
          VERCEL_TOKEN5:     ${{ secrets.VERCEL_TOKEN5 }}
          VERCEL_TEAM_ID5:   ${{ secrets.VERCEL_TEAM_ID5 }}
          # optional settings (leave the secret unset to use the default)
          SENDER_NAME:                ${{ secrets.SENDER_NAME }}
          REVAMP_SENDER_EMAIL:        ${{ secrets.REVAMP_SENDER_EMAIL }}
          REVAMP_CONTACT_PHONE:       ${{ secrets.REVAMP_CONTACT_PHONE }}
          REVAMP_DEFAULT_INDUSTRY:    ${{ secrets.REVAMP_DEFAULT_INDUSTRY }}
          REVAMP_DEFAULT_CITY:        ${{ secrets.REVAMP_DEFAULT_CITY }}
          REVAMP_BATCH_SIZE:          ${{ secrets.REVAMP_BATCH_SIZE }}
          REVAMP_MAX_PER_RUN:         ${{ secrets.REVAMP_MAX_PER_RUN }}
          REVAMP_TEMPLATE:            ${{ secrets.REVAMP_TEMPLATE }}
          REVAMP_PRICE_HOSTED_USD:    ${{ secrets.REVAMP_PRICE_HOSTED_USD }}
          REVAMP_PRICE_TRANSFER_USD:  ${{ secrets.REVAMP_PRICE_TRANSFER_USD }}
          REVAMP_VERCEL_MAX_PROJECTS: ${{ secrets.REVAMP_VERCEL_MAX_PROJECTS }}
        run: node scripts/revamp-build.js
