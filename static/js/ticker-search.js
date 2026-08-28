/*
 * Ticker/name autocomplete, shared by the consolidated-analysis and
 * execute-commands forms.
 *
 * Alpine rather than htmx because the highlighted row is client state: moving it
 * with the arrow keys through htmx would cost a server round trip per keystroke.
 *
 * Suggestions come from companies ALREADY STORED. On the analysis form that is
 * the whole universe - you can only analyse what you have. On Execute Commands
 * it deliberately suggests without restricting: the point of that page is
 * adding companies, so an unrecognised ticker must still submit. What it
 * catches there is the other common case - topping up a company you already
 * track, where the source has to match the one that produced it.
 *
 * `sourceField` is optional. When given, picking a stored company also selects
 * the provider it came from, so re-ingesting a DART ticker doesn't quietly go
 * to FMP and fail on a profile that doesn't exist there.
 */
function tickerSearch(endpoint, sourceField) {
  return {
    open: false,
    results: [],
    highlighted: -1,
    controller: null,

    close() {
      this.open = false;
      this.highlighted = -1;
    },

    async search(term) {
      const query = (term || '').trim();
      if (query.length < 2) {
        this.results = [];
        this.close();
        return;
      }
      // Drop the in-flight request: keystrokes outrun the network, and a slow
      // early response would otherwise overwrite a newer one.
      if (this.controller) this.controller.abort();
      this.controller = new AbortController();
      try {
        const response = await fetch(endpoint + '?q=' + encodeURIComponent(query), {
          signal: this.controller.signal,
        });
        if (!response.ok) return;
        this.results = (await response.json()).results || [];
        this.highlighted = -1;
        this.open = this.results.length > 0;
      } catch (error) {
        if (error.name !== 'AbortError') this.results = [];
      }
    },

    move(delta) {
      if (!this.results.length) return;
      this.open = true;
      const count = this.results.length;
      this.highlighted = (this.highlighted + delta + count) % count;
    },

    choose(event) {
      // Enter with a row highlighted picks it; Enter with none submits the form
      // as usual, so typing a ticker in full and hitting return still works -
      // which on Execute Commands is how a brand-new company gets added.
      if (this.highlighted < 0 || !this.results.length) return;
      event.preventDefault();
      this.pick(this.results[this.highlighted]);
    },

    pick(result) {
      this.$refs.input.value = result.ticker;
      this.close();

      if (sourceField && result.source) {
        const select = document.querySelector('[name="' + sourceField + '"]');
        // Only if the provider is actually on offer - an unknown value would
        // leave the select showing its first option while holding another.
        if (select && Array.from(select.options).some((o) => o.value === result.source)) {
          select.value = result.source;
          select.dispatchEvent(new Event('change', { bubbles: true }));
        }
      }

      // `.value` alone fires nothing; the analysis form's htmx binding listens
      // for `change` to reload the fiscal-date range.
      this.$refs.input.dispatchEvent(new Event('change', { bubbles: true }));
    },
  };
}
