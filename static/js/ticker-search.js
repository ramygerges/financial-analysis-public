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
 * `sources` is optional. When given, the component also owns the data-source
 * select: FMP is offered for every ticker as the primary source, and an exchange
 * suffix listed in `sources.fallbacks` adds its one alternative. So 054950.KQ
 * offers DART and 1346.HK offers FMP alone. A ticker in `sources.filed` also
 * offers the statements transcribed for it. Picking a stored company also
 * selects the provider it came from, so re-ingesting a DART ticker doesn't
 * quietly go to FMP and fail on a profile that doesn't exist there.
 *
 * The dropdown is a convenience, not the enforcement - the server rejects a
 * source the ticker's exchange has no fallback for, whatever the form posts.
 */
function tickerSearch(endpoint, sources) {
  return {
    open: false,
    results: [],
    highlighted: -1,
    controller: null,
    ticker: (sources && sources.initialTicker) || '',
    source: (sources && sources.initialSource) || 'fmp',

    /* Exchange suffix of the current ticker: "054950.KQ" -> "KQ". */
    suffix() {
      const value = (this.ticker || '').trim().toUpperCase();
      return value.includes('.') ? value.split('.').pop() : '';
    },

    /* FMP always, plus whatever fallbacks the exchange has, best first. An
       exchange may name several - Hong Kong has two with different trade-offs.
       Transcribed filings last, for the tickers that have them. */
    availableSources() {
      if (!sources) return [];
      const fallbacks = sources.fallbacks[this.suffix()] || [];
      const filed = (sources.filed || []).includes((this.ticker || '').trim().toUpperCase());
      return ['fmp', ...fallbacks, ...(filed ? ['filings'] : [])];
    },

    sourceLabel(name) {
      return (sources && sources.labels[name]) || name;
    },

    /* Typing a ticker whose exchange drops the current source falls back to the
       primary, so the select can never hold an option it isn't showing. */
    onTicker(value) {
      this.ticker = value;
      if (sources && !this.availableSources().includes(this.source)) {
        this.source = 'fmp';
      }
      this.search(value);
    },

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

      this.ticker = result.ticker;
      // Only if the provider is on offer for this exchange - an unavailable one
      // would leave the select holding a value it isn't showing, and the server
      // would reject it on submit.
      if (sources && result.source && this.availableSources().includes(result.source)) {
        this.source = result.source;
      }

      // `.value` alone fires nothing; the analysis form's htmx binding listens
      // for `change` to reload the fiscal-date range.
      this.$refs.input.dispatchEvent(new Event('change', { bubbles: true }));
    },
  };
}

/*
 * The company switcher in the View Metrics heading.
 *
 * Same suggestions as `tickerSearch`, but the heading is not a form field:
 * clicking the company name turns it into the search box, and picking a result
 * navigates to that company's metrics page. Switching without a detour through
 * the company list is the whole point, so the open tab rides along in the
 * hash - leave one company on Valuation and the next one opens on Valuation.
 *
 * `detailUrl` is the detail route with `__ID__` where the company id goes,
 * built by url_for in the template so the path stays the router's business.
 */
function tickerSwitcher(endpoint, detailUrl) {
  return {
    ...tickerSearch(endpoint),

    editing: false,

    /* The input is x-show'd rather than created on demand, so focusing it has
       to wait for Alpine to unhide it. Selecting the text means typing
       replaces the current ticker instead of appending to it. */
    edit() {
      this.editing = true;
      this.$nextTick(() => {
        this.$refs.input.focus();
        this.$refs.input.select();
        this.search(this.$refs.input.value);
      });
    },

    /* Escape or a click outside puts the heading back, discarding whatever was
       half-typed - the page is still showing the company it always was. */
    cancel() {
      if (!this.editing) return;
      this.editing = false;
      this.results = [];
      this.close();
      this.$refs.input.value = this.$refs.input.defaultValue;
    },

    /* Enter takes the highlighted row, or the top one when the ticker was
       typed in full and the arrows never touched. There is no form to submit
       here, so the form pages' fall-through would just be a dead end. */
    submit(event) {
      event.preventDefault();
      const result = this.results[this.highlighted] || this.results[0];
      if (result) this.pick(result);
    },

    pick(result) {
      const target = new URL(detailUrl.replace('__ID__', result.id), window.location.href);
      // Opening the switcher pre-fills the current ticker, so the company
      // already on screen is the first thing the dropdown offers. Picking it
      // is not a navigation - close the box and leave the page alone.
      if (target.pathname === window.location.pathname) return this.cancel();

      // The hash is the open tab, and the query the period its statements are
      // shown for: both ride along to the next company.
      target.search = window.location.search;
      target.hash = window.location.hash;
      window.location.href = target.href;
    },
  };
}
