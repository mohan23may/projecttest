// 9. Close (card-only chapter): the card stays up for the whole scene.
module.exports = (X) => ({ hold: async () => { await X.sleep(500); } });
