// store/ReportSlice.js
import { createSlice, createAsyncThunk } from "@reduxjs/toolkit";
import axios from "axios";

const API_URL = import.meta.env.VITE_API_URL;

export const generateReport = createAsyncThunk(
  "Report/generateReport",
  async (items) => {
    const res = await axios.post(`${API_URL}/groundtruth_generation/report_generation`, items);
    return res;
  }
);
const ReportSlice = createSlice({
  name: "Report",
  initialState: {
    reportData: [],
    loading: false,
    error: null,
  },
  reducers: {},
  extraReducers: (builder) => {
    builder.addCase(generateReport.fulfilled, (state, action) => {
      state.reportData = action.payload;
    });
  },
});

export default ReportSlice.reducer;
