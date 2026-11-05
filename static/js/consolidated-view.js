/*
 * Consolidated Analysis' two views of the same fiscal dates: Financials, the
 * statements' own lines and the returns on their capital, and Valuation, what
 * the price is measured with. Both tables are on the page from the start, so
 * switching shows one and hides the other with no request.
 *
 * The view goes into the address - a reload, or the page an Update re-fetches
 * to bring in new rows, opens on it - and into the analysis form, so analyzing
 * another ticker stays on it too.
 *
 * The tabs follow the ARIA tabs pattern: the shown one alone is in the tab
 * order, and the arrow keys move between them.
 *
 * ROWS CAN BE HIDDEN. A hidden row leaves its table for the Hidden rows at the
 * bottom of its view, which open to show it with a box to tick it back. Both
 * places are drawn from the start and shown or not from `hidden`, so a row
 * goes and comes back with no request but the one saving it - and if that
 * fails, the page reloads to show what is really saved.
 */

function consolidatedView(initial, hidden, visibilityUrl, viewMetrics) {
  return {
    view: initial,
    hidden,

    switchTo(name) {
      if (name === this.view) return;
      this.view = name;
      const url = new URL(window.location.href);
      url.searchParams.set('view', name);
      // Keeping whatever state htmx's history has stored for the entry.
      history.replaceState(history.state, '', url);
      const field = document.getElementById('view-field');
      if (field) field.value = name;
    },

    // From a tab, the one beside it (`step` -1 or 1), wrapping round, focused.
    step(tab, step) {
      const tabs = [...tab.closest('[role="tablist"]').querySelectorAll('[role="tab"]')];
      const next = tabs[(tabs.indexOf(tab) + step + tabs.length) % tabs.length];
      next.focus();
      next.click();
    },

    isHidden(metric) {
      return this.hidden.includes(metric);
    },

    // Whether any of `metrics` - a section's - is still in its table.
    anyShown(metrics) {
      return metrics.some((metric) => !this.hidden.includes(metric));
    },

    // How many of a view's rows are hidden.
    hiddenCount(view) {
      return viewMetrics[view].filter((metric) => this.hidden.includes(metric)).length;
    },

    async setHidden(metric, hide) {
      if (hide === this.isHidden(metric)) return;
      this.hidden = hide ? [...this.hidden, metric] : this.hidden.filter((name) => name !== metric);
      let saved = false;
      try {
        const body = new URLSearchParams({ metric, hidden: hide ? 'true' : 'false' });
        saved = (await fetch(visibilityUrl, { method: 'POST', body })).ok;
      } catch {
        // Unreachable server: handled as a failed save, below.
      }
      if (!saved) window.location.reload();
    },
  };
}
