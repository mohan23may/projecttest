// H. Close: the safety model and what is simulated (sign-in page)
module.exports = (X) => {
  const { page, moveTo, sleep, moveXY } = X;
  return {
    safety: async () => { await sleep(1500); await moveTo(page.getByText(/^Demo: the back end is simulated/)); },
    simulated: async () => { await moveTo(page.getByText(/Real sign-in is single sign-on/)); await sleep(2000); await moveXY(720, 450); },
    end: async () => { await sleep(500); },
  };
};
