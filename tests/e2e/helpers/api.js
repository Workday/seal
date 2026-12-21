/**
 * Direct API helpers for seeding and cleaning test data.
 * Bypasses the UI for faster test setup.
 */

const http = require('http');
const https = require('https');
const fs = require('fs');
const path = require('path');

const BASE = 'http://localhost:8004';

function request(method, urlPath, body = null, headers = {}) {
  return new Promise((resolve, reject) => {
    const url = new URL(urlPath, BASE);
    const opts = {
      method,
      hostname: url.hostname,
      port: url.port,
      path: url.pathname + url.search,
      headers: { ...headers },
    };

    if (body && typeof body === 'object' && !(body instanceof Buffer)) {
      const json = JSON.stringify(body);
      opts.headers['Content-Type'] = 'application/json';
      opts.headers['Content-Length'] = Buffer.byteLength(json);
      body = json;
    }

    const req = http.request(opts, (res) => {
      const chunks = [];
      res.on('data', (c) => chunks.push(c));
      res.on('end', () => {
        const raw = Buffer.concat(chunks).toString();
        let data;
        try { data = JSON.parse(raw); } catch { data = raw; }
        resolve({ status: res.statusCode, data });
      });
    });

    req.on('error', reject);
    if (body) req.write(body);
    req.end();
  });
}

/** Upload a collection with files via multipart form */
async function createCollection(name, filePaths) {
  const boundary = '----FormBoundary' + Date.now();
  let body = '';

  body += `--${boundary}\r\n`;
  body += `Content-Disposition: form-data; name="collectionName"\r\n\r\n`;
  body += `${name}\r\n`;

  body += `--${boundary}\r\n`;
  body += `Content-Disposition: form-data; name="userName"\r\n\r\n`;
  body += `e2e-test\r\n`;

  for (const fp of filePaths) {
    const fname = path.basename(fp);
    const content = fs.readFileSync(fp);
    body += `--${boundary}\r\n`;
    body += `Content-Disposition: form-data; name="files"; filename="${fname}"\r\n`;
    body += `Content-Type: application/octet-stream\r\n\r\n`;
    body += content.toString('binary') + '\r\n';
  }

  body += `--${boundary}--\r\n`;

  return new Promise((resolve, reject) => {
    const opts = {
      method: 'POST',
      hostname: 'localhost',
      port: 8004,
      path: '/upload_collection',
      headers: {
        'Content-Type': `multipart/form-data; boundary=${boundary}`,
        'Content-Length': Buffer.byteLength(body, 'binary'),
      },
    };

    const req = http.request(opts, (res) => {
      const chunks = [];
      res.on('data', (c) => chunks.push(c));
      res.on('end', () => {
        const raw = Buffer.concat(chunks).toString();
        try { resolve(JSON.parse(raw)); } catch { resolve(raw); }
      });
    });
    req.on('error', reject);
    req.write(body, 'binary');
    req.end();
  });
}

async function getCollections() {
  return request('GET', '/get_collection');
}

async function generateQnA(collectionName, questionType = 'LLM', userIntent = 'general knowledge') {
  return request('POST', '/qna_generation', {
    topic_name: collectionName,
    question_type: questionType,
    user_intent: userIntent,
    user_name: 'e2e-test',
  });
}

async function pollJobStatus(runId, timeoutMs = 120_000) {
  const start = Date.now();
  while (Date.now() - start < timeoutMs) {
    const { data } = await request('GET', `/get_job_run_staus?run_id=${runId}`);
    if (data.result_state === 'SUCCESS' || data.state === 'SUCCESS') return data;
    if (data.result_state === 'FAILED' || data.state === 'FAILED') throw new Error(`Job failed: ${JSON.stringify(data)}`);
    await new Promise((r) => setTimeout(r, 2000));
  }
  throw new Error(`Job ${runId} timed out after ${timeoutMs}ms`);
}

async function getQuestionSets() {
  return request('GET', '/groundtruth_generation/get_question_set');
}

async function getEvaluationList() {
  return request('GET', '/evaluation/get_evaluation_list');
}

async function saveEvaluation(payload) {
  return request('POST', '/evaluation/save_evaluation', payload);
}

async function runEvaluation(payload) {
  return request('POST', '/evaluation/run_evaluation', payload);
}

async function createSuite(payload) {
  return request('POST', '/evaluation/create_evaluation_suite', payload);
}

async function getTargetSystems() {
  return request('GET', '/evaluation/get_target_system');
}

async function deleteEvaluation(payload) {
  return request('POST', '/evaluation/delete_eval', payload);
}

async function deleteSuite(payload) {
  return request('POST', '/evaluation/delete_suite', payload);
}

module.exports = {
  request,
  createCollection,
  getCollections,
  generateQnA,
  pollJobStatus,
  getQuestionSets,
  getEvaluationList,
  saveEvaluation,
  runEvaluation,
  createSuite,
  getTargetSystems,
  deleteEvaluation,
  deleteSuite,
};
