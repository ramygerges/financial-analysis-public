/*
 * Answer boxes that grow with what is typed into them, so the same box holds a
 * figure like "$2M" or a few paragraphs.
 *
 * The CSS does this by itself (`field-sizing: content`) wherever the browser
 * supports it. This is the fallback for browsers that do not: every box marked
 * `data-autogrow` is resized to its content as it is typed in. In a browser
 * that supports the property it returns before doing anything, so the two
 * never both set the height.
 */

(function () {
  if (window.CSS && CSS.supports('field-sizing', 'content')) return;

  function fit(box) {
    // Collapse first, or a box could only ever grow: scrollHeight never
    // reports less than the height the box already has.
    box.style.height = 'auto';
    // scrollHeight leaves out the border, and the box is sized border-box.
    box.style.height = box.scrollHeight + box.offsetHeight - box.clientHeight + 'px';
  }

  document.addEventListener('input', function (event) {
    if (event.target.matches('textarea[data-autogrow]')) fit(event.target);
  });

  // Anything already filled in when the page loads, such as text the browser
  // restores on Back.
  document.querySelectorAll('textarea[data-autogrow]').forEach(fit);
})();
