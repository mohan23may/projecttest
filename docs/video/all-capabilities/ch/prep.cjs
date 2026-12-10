// shared prep: the contract is signed (as in chapter 1), then sign in as admin with the guide closed and open a page
const signContract = async (X) => {
  const c = await X.api("GET", "/v1/platform/contract");
  if (!c.sign_off) await X.api("POST", "/v1/platform/contract/accept");
};
module.exports = async (X, path, guide = false) => {
  await X.page.evaluate((g) => window.localStorage.setItem("console.guide", g ? "open" : "closed"), guide);
  await signContract(X);
  await X.signIn("admin@harbourbank.test");
  await X.go(path);
};
module.exports.signContract = signContract;
