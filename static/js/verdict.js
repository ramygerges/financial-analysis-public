/*
 * The verdict on a business analysis (templates/partials/analysis_verdict.html):
 * which of the three outcomes it ended at, saved the moment one is picked.
 *
 * The card holds every part of every outcome at once - the reason a business
 * was rejected, the thesis for one worth owning - and the verdict decides
 * which of them is SHOWN. So picking one asks the server for nothing but the
 * save: no part of the page is replaced, and a thesis half-written is never
 * swapped out from under the cursor by a click on the picker.
 *
 * A save answers with the verdict as stored and the day it was decided, which
 * is what the card then shows. Arriving at the outcome worth a thesis also
 * tells the buy-price line to load itself (`verdict-good`, which htmx is
 * listening for on the page): that line comes from Yahoo, so it is not
 * fetched until there is a price worth comparing.
 */

function verdictCard({ url, verdict, decided }) {
  return {
    verdict,
    decided,
    saving: false,
    error: '',

    get rejected() {
      return this.verdict === 'red_flags' || this.verdict === 'fails_parameters';
    },

    get good() {
      return this.verdict === 'good_business';
    },

    // `picked` is one of the three outcomes, or '' to go back to undecided.
    async choose(picked) {
      if (picked === this.verdict || this.saving) return;
      this.error = '';
      this.saving = true;
      try {
        const response = await fetch(url, { method: 'POST', body: new URLSearchParams({ verdict: picked }) });
        if (!response.ok) {
          const body = await response.json().catch(() => ({}));
          this.error = typeof body.detail === 'string' ? body.detail : 'Could not save - try again.';
          return;
        }
        const saved = await response.json();
        this.verdict = saved.verdict;
        this.decided = saved.decided;
        if (this.good) this.$dispatch('verdict-good');
      } catch {
        this.error = 'Could not reach the server - try again.';
      } finally {
        this.saving = false;
      }
    },
  };
}
