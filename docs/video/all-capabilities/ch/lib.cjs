// Shared helpers for the chapters: sign out and in as another user on camera, and the tid locator.
module.exports = (X) => {
  const { page, click, moveTo, sleep, settle } = X;
  const tid = (t) => page.locator(`[data-testid="${t}"]`).first();
  const signOut = async () => {
    const plain = page.getByRole("button", { name: "Sign out", exact: true });
    if (await plain.isVisible().catch(() => false)) { await click(plain, 400); return; }
    await click(page.getByRole("button", { name: "Account" }), 200); await click(page.getByRole("menuitem", { name: "Sign out" }), 400);
  };
  const signInAs = async (email) => {
    await moveTo(page.getByText(email, { exact: true }));
    await click(page.locator("li", { hasText: email }).getByRole("button", { name: "Sign in" }), 400);
    await page.getByRole("heading", { name: /projects/i }).first().waitFor({ timeout: 15000 }); await settle();
  };
  const switchTo = async (email) => { await signOut(); await signInAs(email); };
  return { tid, signOut, signInAs, switchTo };
};
