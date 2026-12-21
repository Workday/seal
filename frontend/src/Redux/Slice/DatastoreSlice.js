// store/collectionSlice.js
import { createSlice, createAsyncThunk } from "@reduxjs/toolkit";
import axios from "axios";

const API_URL = import.meta.env.VITE_API_URL;

export const fetchCollections = createAsyncThunk(
  "collection/fetch",
  async () => {
    let res = await axios.get(`${API_URL}/get_collection`);
    return res.data;
  }
);

export const addCollections = createAsyncThunk(
  "collection/add",
  async (items) => {
    const res = await axios.post(`${API_URL}/upload_collection`, items);
    return res;
  }
);

export const addBulkCollection = createAsyncThunk(
  "bulkCollection/add",
  async (items) => {
    const res = await axios.post(`${API_URL}/bulk_upload`, items);
    return res;
  }
);

export const readBulkUpload = createAsyncThunk(
  "bulkCollection/read",
  async ({ collection_id }, { rejectWithValue }) => {
    try {
      const res = await axios.post(
        `${API_URL}/groundtruth_generation/read_bulk_upload`,
        { collection_id }
      );
      return res.data;
    } catch (error) {
      return rejectWithValue(error.response?.data || error.message);
    }
  }
);

export const editCollections = createAsyncThunk(
  "collection/edit",
  async (items) => {
    try {
      const res = await axios.post(`${API_URL}/groundtruth_generation/update_collection`, items);
      return res;

    } catch (error) {
      console.log(error, "MMMMM")
    }
  }
);

export const generateQna = createAsyncThunk(
  "collection/generateQna",
  async (notebookParams, { rejectWithValue }) => {
    try {
      const payload = {
        notebook_params: notebookParams,
      };
      const res = await axios.post(`${API_URL}/qna_generation`, payload, {
        headers: {
          "Content-Type": "application/json",
        },
      });
      return res;
    } catch (error) {
      return rejectWithValue(error.response?.data || error.message);
    }
  }
);

export const fetchQnaStatus = createAsyncThunk(
  "collection/fetchQnaStatus",
  async (runId, { rejectWithValue }) => {
    try {
      const response = await axios.get(
        `${API_URL}/get_job_run_staus?run_id=${runId}`
      );
      return response.data;
    } catch (error) {
      return rejectWithValue(error.response?.data || error.message);
    }
  }
);

const DataStoreSlice = createSlice({
  name: "collection",
  initialState: {
    list: [],
    editList: [],
    bulkUploadData: [],
    loading: false,
    error: null,
    qnaResult: null,
    qnaStatus: null,
  },
  reducers: {},
  extraReducers: (builder) => {
    builder
      .addCase(fetchCollections.pending, (state) => {
        state.loading = true;
        state.error = null;
      })
      .addCase(fetchCollections.fulfilled, (state, action) => {
        state.loading = false;
        state.list = action.payload;
      })
      .addCase(fetchCollections.rejected, (state, action) => {
        state.loading = false;
        state.error = action.error.message;
      })
      .addCase(addCollections.fulfilled, (state, action) => {
        const uniqueSet = new Set([...state.list, action.payload]);
        state.list = Array.from(uniqueSet);
      })
      .addCase(addBulkCollection.fulfilled, (state, action) => {
        const uniqueSet = new Set([...state.list, action.payload]);
        state.list = Array.from(uniqueSet);
      })
      .addCase(editCollections.fulfilled, (state) => {
        const uniqueSet = new Set([...state.editList]);
        state.editList = Array.from(uniqueSet);
      })
      .addCase(generateQna.fulfilled, (state, action) => {
        state.qnaResult = action.payload;
      })
      .addCase(generateQna.rejected, (state, action) => {
        state.error = action.payload;
      })
      .addCase(fetchQnaStatus.fulfilled, (state, action) => {
        state.qnaStatus = action.payload;
      })
      .addCase(fetchQnaStatus.rejected, (state, action) => {
        state.error = action.payload;
      });
  },
});

export default DataStoreSlice.reducer;
