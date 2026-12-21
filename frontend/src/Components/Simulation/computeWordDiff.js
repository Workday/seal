/** Word-level diff via longest common subsequence. Returns tagged word arrays. */
export default function computeWordDiff(textA, textB) {
  if (!textA || !textB) return { wordsA: [], wordsB: [] };
  const a = textA.split(/(\s+)/);
  const b = textB.split(/(\s+)/);
  const m = a.length, n = b.length;
  // LCS table (space-optimized for short texts)
  const dp = Array.from({ length: m + 1 }, () => new Uint16Array(n + 1));
  for (let i = 1; i <= m; i++)
    for (let j = 1; j <= n; j++)
      dp[i][j] = a[i - 1] === b[j - 1] ? dp[i - 1][j - 1] + 1 : Math.max(dp[i - 1][j], dp[i][j - 1]);
  // Backtrack to tag each word
  const tagA = new Array(m).fill("only_a");
  const tagB = new Array(n).fill("only_b");
  let i = m, j = n;
  while (i > 0 && j > 0) {
    if (a[i - 1] === b[j - 1]) { tagA[i - 1] = "common"; tagB[j - 1] = "common"; i--; j--; }
    else if (dp[i - 1][j] >= dp[i][j - 1]) i--;
    else j--;
  }
  return {
    wordsA: a.map((w, idx) => ({ word: w, status: tagA[idx], tokenKey: `a-${idx}` })),
    wordsB: b.map((w, idx) => ({ word: w, status: tagB[idx], tokenKey: `b-${idx}` })),
  };
}
