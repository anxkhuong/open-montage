// Websites that receive payments. Add / remove one here and run `npm run deploy`.
//   id      : must equal that website's `wallet.bankSiteId`
//   prefix  : letters that start its order codes (`wallet.refPrefix`), unique per website
//   webhook : https endpoint of that website
//   default : receives incoming money whose content has no known code ("unmatched" list)
export const SITES = [
  { id: "xuongphimai", prefix: "XP", webhook: "https://xuongphimai.com/api/payments/bank/webhook", default: true },
];
