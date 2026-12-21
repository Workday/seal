// store/slices/tableSlice.js
import { createSlice, createAsyncThunk } from "@reduxjs/toolkit";
import axios from "axios";


const API_URL = import.meta.env.VITE_API_URL;


export const fetchExcelSheetData = createAsyncThunk(
  "table/fetchExcelSheetData",
  async (payload) => {
    const response = await axios.post(`${API_URL}/get_question_groundtruth`,payload);
    return response.data;
  }
);
export const fetchFinalizeData = createAsyncThunk(
  "table/fetchFinalizeData",
  async (payload) => {
    console.log(payload,"payload")
    const response = await axios.put(`${API_URL}/groundtruth_generation/update_question`,payload); 
    return response;
  }
);

export const getTopicModelling = createAsyncThunk(
  "topicModelling/getTopicModelling",
  async (payload, { rejectWithValue }) => {
    try {
      const response = await axios.post('/api/topic-modelling', payload);
      return response?.data;
    } catch (error) {
      return rejectWithValue(error.response?.data || error.message);
    }
  }
);

const ExcelsheetSlice = createSlice({
  name: "table",
  initialState: {
    data: [],
    finalizeData:[],
    status: "idle",
    error: null,
  },
  reducers: {
    setTableData(state, action) {
      state.data = action.payload;
    },
  },
  extraReducers: (builder) => {
    builder
      .addCase(getTopicModelling.pending, (state) => {
        state.loading = true;
        state.error = null;
      })
      .addCase(getTopicModelling.fulfilled, (state, action) => {
        state.loading = false;
        state.data = action.payload;
      })
      .addCase(getTopicModelling.rejected, (state, action) => {
        state.loading = false;
        state.error = action.payload;
      })
      .addCase(fetchExcelSheetData.pending, (state) => {
        state.status = "loading";
      })
      .addCase(fetchExcelSheetData.fulfilled, (state, action) => {
        state.status = "succeeded";
        state.data = action.payload;
      })
      .addCase(fetchExcelSheetData.rejected, (state, action) => {
        state.status = "failed";
        state.error = action.error.message;
      })
      .addCase(fetchFinalizeData.pending, (state) => {
        state.status = "loading";
      })
      .addCase(fetchFinalizeData.fulfilled, (state, action) => {
        state.status = "succeeded";
        state.finalizeData = action.payload;
      })
      .addCase(fetchFinalizeData.rejected, (state, action) => {
        state.status = "failed";
        state.error = action.error.message;
      });
  },
});

export const { setTableData } = ExcelsheetSlice.actions;
export default ExcelsheetSlice.reducer;
