using System;
using System.Net.Http;
using System.Text;
using System.Text.Json;
using System.Threading;
using System.Threading.Tasks;
using OpenPixel.Core;

namespace OpenPixel.Services
{
    // The island's link to his Jarvis account: what is due, and which workflow to run.
    // The Jarvis server holds the token and does the owner check, so the island carries
    // no key of its own — it only asks, and shows what comes back.
    internal static class JarvisTools
    {
        private static readonly HttpClient Http = new HttpClient { Timeout = TimeSpan.FromSeconds(15) };
        private static int _remBusy, _wfBusy;
        private static long _wfLastSent = 0;

        private static string BaseUrl(global::OpenPixel.Core.GlobalAppState state)
        {
            string env = Environment.GetEnvironmentVariable("JARVIS_URL");
            string url = string.IsNullOrWhiteSpace(env) ? state.JarvisServerUrl : env;
            return (url ?? "").TrimEnd('/');
        }

        public static void AskAccount(global::OpenPixel.Core.GlobalAppState state)
        {
            string got = OpenPixel.UI.TextPromptForm.Ask(
                "Jarvis account",
                "The Jarvis profile these panels read. Workflows only run when this is the account that owns the repository.",
                state.JarvisAccount ?? "");
            if (got == null) return;
            lock (state.SyncRoot)
            {
                state.JarvisAccount = got.Trim();
                state.JarvisRemindersAt = 0;
                state.JarvisWorkflowsAt = 0;
                state.JarvisToolsWhy = "";
            }
            try { global::OpenPixel.Core.ConfigManager.SaveAtomic(state); } catch { }
            RefreshReminders(state);
            RefreshWorkflows(state);
        }

        public static void RefreshReminders(global::OpenPixel.Core.GlobalAppState state)
        {
            if (Interlocked.CompareExchange(ref _remBusy, 1, 0) != 0) return;
            Task.Run(async () =>
            {
                try
                {
                    string account = state.JarvisAccount ?? "";
                    string url = $"{BaseUrl(state)}/api/reminders?user={Uri.EscapeDataString(account)}&tz={Uri.EscapeDataString(TimeZoneInfo.Local.Id)}";
                    using var res = await Http.GetAsync(url).ConfigureAwait(false);
                    string body = await res.Content.ReadAsStringAsync().ConfigureAwait(false);
                    var rows = new System.Collections.Generic.List<global::OpenPixel.Core.ReminderRow>();
                    string why = res.IsSuccessStatusCode ? "" : $"reminders said {(int)res.StatusCode}";
                    if (res.IsSuccessStatusCode)
                    {
                        using var doc = JsonDocument.Parse(body);
                        if (doc.RootElement.TryGetProperty("items", out var items) && items.ValueKind == JsonValueKind.Array)
                        {
                            foreach (var it in items.EnumerateArray())
                            {
                                if (rows.Count >= 6) break;
                                long due = it.TryGetProperty("dueAt", out var d) && d.TryGetInt64(out long ms) ? ms : 0;
                                rows.Add(new global::OpenPixel.Core.ReminderRow
                                {
                                    Id = it.TryGetProperty("id", out var i) ? (i.GetString() ?? "") : "",
                                    Label = it.TryGetProperty("label", out var l) ? (l.GetString() ?? "") : "",
                                    Type = it.TryGetProperty("type", out var t) ? (t.GetString() ?? "") : "",
                                    When = due > 0 ? DateTimeOffset.FromUnixTimeMilliseconds(due).ToLocalTime().ToString("HH:mm") : ""
                                });
                            }
                        }
                        if (string.IsNullOrWhiteSpace(account)) why = "Link an account to see its reminders";
                    }
                    lock (state.SyncRoot)
                    {
                        state.JarvisReminders.Clear();
                        state.JarvisReminders.AddRange(rows);
                        state.JarvisToolsWhy = why;
                        state.JarvisRemindersAt = Environment.TickCount64;
                    }
                }
                catch (Exception ex)
                {
                    lock (state.SyncRoot)
                    {
                        state.JarvisToolsWhy = "Jarvis server unreachable (" + ex.GetType().Name + ")";
                        state.JarvisRemindersAt = Environment.TickCount64;
                    }
                }
                finally { Interlocked.Exchange(ref _remBusy, 0); }
            });
        }

        public static void RefreshWorkflows(global::OpenPixel.Core.GlobalAppState state)
        {
            if (Interlocked.CompareExchange(ref _wfBusy, 1, 0) != 0) return;
            Task.Run(async () =>
            {
                try
                {
                    string account = state.JarvisAccount ?? "";
                    using var res = await Http.GetAsync($"{BaseUrl(state)}/api/github/workflows?user={Uri.EscapeDataString(account)}").ConfigureAwait(false);
                    string body = await res.Content.ReadAsStringAsync().ConfigureAwait(false);
                    var rows = new System.Collections.Generic.List<global::OpenPixel.Core.WorkflowRow>();
                    bool owner = false;
                    string why = "";
                    if (res.IsSuccessStatusCode)
                    {
                        using var doc = JsonDocument.Parse(body);
                        owner = true;
                        if (doc.RootElement.TryGetProperty("workflows", out var list) && list.ValueKind == JsonValueKind.Array)
                        {
                            foreach (var w in list.EnumerateArray())
                            {
                                if (rows.Count >= 6) break;
                                rows.Add(new global::OpenPixel.Core.WorkflowRow
                                {
                                    Id = w.TryGetProperty("id", out var i) && i.ValueKind == JsonValueKind.Number ? i.GetRawText() : "",
                                    Name = w.TryGetProperty("name", out var n) ? (n.GetString() ?? "") : "",
                                    File = w.TryGetProperty("file", out var f) ? (f.GetString() ?? "") : "",
                                    State = w.TryGetProperty("state", out var s) ? (s.GetString() ?? "") : ""
                                });
                            }
                        }
                    }
                    else
                    {
                        try
                        {
                            using var doc = JsonDocument.Parse(body);
                            why = doc.RootElement.TryGetProperty("error", out var e) ? (e.GetString() ?? "") : $"workflows said {(int)res.StatusCode}";
                        }
                        catch { why = $"workflows said {(int)res.StatusCode}"; }
                    }
                    lock (state.SyncRoot)
                    {
                        state.JarvisWorkflows.Clear();
                        state.JarvisWorkflows.AddRange(rows);
                        state.JarvisOwner = owner;
                        state.JarvisToolsWhy = why;
                        state.JarvisWorkflowsAt = Environment.TickCount64;
                    }
                }
                catch (Exception ex)
                {
                    lock (state.SyncRoot)
                    {
                        state.JarvisToolsWhy = "Jarvis server unreachable (" + ex.GetType().Name + ")";
                        state.JarvisWorkflowsAt = Environment.TickCount64;
                    }
                }
                finally { Interlocked.Exchange(ref _wfBusy, 0); }
            });
        }

        public static void RunWorkflow(global::OpenPixel.Core.GlobalAppState state, string file)
        {
            if (string.IsNullOrWhiteSpace(file)) return;
            if (Environment.TickCount64 - _wfLastSent < 5000)
            {
                lock (state.SyncRoot) { state.JarvisWorkflowResult = "a run has just started, give it a moment"; }
                return;
            }
            _wfLastSent = Environment.TickCount64;
            Task.Run(async () =>
            {
                try
                {
                    using var res = await Http.PostAsync($"{BaseUrl(state)}/api/github/dispatch",
                        new StringContent(JsonSerializer.Serialize(new { workflow = file, user = state.JarvisAccount }),
                                          Encoding.UTF8, "application/json")).ConfigureAwait(false);
                    string body = await res.Content.ReadAsStringAsync().ConfigureAwait(false);
                    string msg = res.IsSuccessStatusCode ? $"{file} dispatched" : $"failed: {body}";
                    lock (state.SyncRoot) { state.JarvisWorkflowResult = msg; }
                }
                catch (Exception ex)
                {
                    lock (state.SyncRoot) { state.JarvisWorkflowResult = "dispatch failed (" + ex.GetType().Name + ")"; }
                }
            });
        }
    }
}
