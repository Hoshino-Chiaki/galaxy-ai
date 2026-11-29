// A page may already be navigating after a website action. A second goto can
// lose that race even though the website's own navigation succeeds.
async function navigateWithRedirect(page, target, options, expectedLanding) {
  try {
    await page.goto(target, options);
  } catch (error) {
    if (!/interrupted by another navigation|net::ERR_ABORTED/i.test(String(error.message))) throw error;
    // Accept only the caller's original success destination, never the mere
    // presence of an interrupted request. Do not retry the website action.
    await page.waitForURL(expectedLanding, options);
  }
}

module.exports = { navigateWithRedirect };
