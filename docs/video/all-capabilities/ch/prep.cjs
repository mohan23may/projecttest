// shared prep: sign in as admin with the guide closed, open a page
module.exports = async (X, path, guide = false) => {
  await X.page.evaluate((g) => window.localStorage.setItem("console.guide", g ? "open" : "closed"), guide);
  await X.signIn("admin@harbourbank.test");
  await X.go(path);
};
