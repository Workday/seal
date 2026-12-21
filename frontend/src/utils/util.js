export const formatScore = (scoreValue) => {
    return typeof scoreValue === "number" ? scoreValue.toFixed(2) : "NA";
};