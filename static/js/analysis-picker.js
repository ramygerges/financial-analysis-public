/*
 * The company picker on the Analyses page, which starts a business analysis -
 * or opens the one that already exists.
 *
 * The suggestions are `tickerSearch`'s (static/js/ticker-search.js): companies
 * already stored, by ticker or name. Picking one fills the form's hidden ticker
 * and name. A company that is not stored can still be analysed, by name alone:
 * whatever has been typed is offered as the last row, and it is what the form
 * sends when nothing was picked.
 *
 * `analysed` maps tickers, and lower-cased names, to the analyses that exist,
 * so the button can say "Open analysis" for a company that has one. The server
 * decides by the same two keys whatever this says; this only says it first.
 */

// How long typing pauses before the suggestions are fetched.
const PICKER_PAUSE_MS = 200;

function analysisPicker(endpoint, analysed, typed) {
  const suggestions = tickerSearch(endpoint);
  return {
    ...suggestions,
    // What is typed is kept at once and only the search waits, so a name typed
    // and submitted quickly is sent whole.
    query: typed || '',
    picked: null,
    searchPause: 0,

    onType(value) {
      this.query = value;
      this.picked = null;
      clearTimeout(this.searchPause);
      this.searchPause = setTimeout(() => this.search(value), PICKER_PAUSE_MS);
    },

    async search(term) {
      await suggestions.search.call(this, term);
      // Open whenever something is typed: the by-name row is on offer even when
      // nothing matches, which is when it is needed.
      this.open = Boolean(this.query.trim());
    },

    pick(result) {
      this.picked = result;
      this.query = `${result.ticker} - ${result.name}`;
      this.$refs.input.value = this.query;
      this.close();
    },

    // "Not listed? Analyze it by name" does what it says: starts that analysis
    // at once, with the typed name. (Putting the cursor back in the box instead
    // re-opened the suggestions over the button.) Through the input's form:
    // `$el` here is the row that was clicked, not the component's form.
    byName() {
      this.picked = null;
      this.close();
      this.$refs.input.form.requestSubmit();
    },

    analysedAt(result) {
      return analysed.tickers[(result.ticker || '').toUpperCase()] || null;
    },

    existing() {
      if (this.picked) return this.analysedAt(this.picked);
      const typedName = this.query.trim();
      return analysed.names[typedName.toLowerCase()] || analysed.tickers[typedName.toUpperCase()] || null;
    },

    ready() {
      return Boolean(this.picked || this.query.trim());
    },

    // Says what the click will do. Typed but not picked is an analysis by that
    // name - which, with the real company sitting in the suggestions, is worth
    // saying before it is started by accident.
    action() {
      if (this.existing()) return 'Open analysis';
      if (!this.picked && this.query.trim()) return 'Analyze by name';
      return 'Start analysis';
    },
  };
}
